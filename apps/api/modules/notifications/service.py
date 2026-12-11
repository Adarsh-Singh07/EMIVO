"""Notification service: consumes outbox events, renders templates, delivers
email (Resend) and writes in-app notification rows. Runs inside the ARQ
worker — never inside API request transactions."""
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.exceptions import DomainException
from modules.notifications.models import Notification
from modules.notifications.providers import get_email_provider
from modules.notifications.templates import TEMPLATES

logger = logging.getLogger(__name__)

# In-app notification titles per event type
IN_APP: dict[str, tuple[str, str]] = {
    "order.created": ("Order placed", "Your order {order_number} has been placed."),
    "payment.captured": ("Payment received", "Payment for {order_number} was successful."),
    "payment.failed": ("Payment failed", "Payment for {order_number} failed."),
    "order.shipped": ("Order shipped", "Your order {order_number} has been shipped."),
    "order.out_for_delivery": (
        "Out for delivery",
        "Your order {order_number} arrives today — share the delivery OTP only after open-box inspection.",
    ),
    "order.delivered": ("Order delivered", "Your order {order_number} was delivered."),
    "order.cancelled": ("Order cancelled", "Your order {order_number} was cancelled."),
    "order.refunded": ("Refund initiated", "Refund for {order_number} is on its way."),
    "order.refund_status": ("Refund update", "Refund status updated for order {order_number}."),
    "return.requested": ("Return requested", "Return {return_number} for order {order_number} was submitted."),
    "return.approved": ("Return approved", "Return {return_number} for order {order_number} was approved."),
    "return.pickup_scheduled": ("Pickup scheduled", "Pickup scheduled for return {return_number} ({order_number})."),
    "return.rejected": ("Return update", "Return {return_number} for order {order_number} could not be approved."),
    "return.refunded": ("Return refunded", "Refund for return {return_number} ({order_number}) has been processed."),
    "stock_alert.subscribed": ("Restock alert active", "We'll alert you on WhatsApp & email when {product_name} is back in stock."),
    "product.back_in_stock": ("Back in stock", "{product_name} is available again on ELEKTRIX."),
}


class NotificationService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.email_provider = get_email_provider()

    # ------------------------------------------------------------------ #
    # Outbox processing (worker entrypoint)                                #
    # ------------------------------------------------------------------ #

    async def process_outbox_event(self, event_id: str) -> bool:
        """Deliver one outbox event. Returns True when processed (or
        permanently skipped). Raises on transient failure for retry."""
        res = await self.session.execute(
            text("SELECT id, tenant_id, type, payload, attempts FROM outbox_events WHERE id = :eid"),
            {"eid": event_id},
        )
        row = res.mappings().first()
        if not row:
            return True
        if str(row["id"]) != str(event_id):
            return True

        event_type = row["type"]
        payload: dict = row["payload"]

        try:
            await self._dispatch(event_type, payload)
            await self.session.execute(
                text("""
                    UPDATE outbox_events
                    SET status = 'processed', processed_at = now(), last_error = NULL
                    WHERE id = :eid
                """),
                {"eid": event_id},
            )
            await self.session.commit()
            return True
        except Exception as exc:
            attempts = row["attempts"] + 1
            status = "failed" if attempts >= 5 else "pending"
            await self.session.rollback()
            await self.session.execute(
                text("""
                    UPDATE outbox_events
                    SET attempts = :a, status = :s, last_error = :err
                    WHERE id = :eid
                """),
                {"a": attempts, "s": status, "err": str(exc)[:500], "eid": event_id},
            )
            await self.session.commit()
            logger.warning("outbox event %s failed (attempt %s): %s", event_id, attempts, exc)
            return status == "failed"  # permanent failure is "handled"

    async def _dispatch(self, event_type: str, payload: dict) -> None:
        # Set RLS context so notification inserts are permitted
        tenant = payload.get("business_id") or payload.get("tenant_id")
        if not tenant and event_type in TEMPLATES or event_type in IN_APP:
            tenant = await self._store_business_id()
        if tenant:
            await self.session.execute(
                text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(tenant)}
            )

        user_id = payload.get("user_id")

        # 1. Email
        if event_type in TEMPLATES:
            from modules.users.profile_sync import is_placeholder_name, is_synthetic_email, split_full_name

            render_payload = dict(payload)
            email = await self._resolve_deliverable_email(render_payload, user_id)
            if is_placeholder_name(render_payload.get("first_name")):
                sa = render_payload.get("shipping_address")
                full = sa.get("full_name") if isinstance(sa, dict) else ""
                if not full and render_payload.get("order_id"):
                    full = await self._order_shipping_name(str(render_payload["order_id"]))
                if full and not is_placeholder_name(full):
                    fn, _ = split_full_name(full)
                    render_payload["first_name"] = fn

            if email and not is_synthetic_email(email) and not email.lower().endswith("@deleted.elektrix.invalid"):
                # Sender routing: support-desk mail goes out as support@,
                # internal staff digests as admin@, everything else (OTP,
                # order/payment events, cart reminders) as no-reply@ with
                # Reply-To pointing at the support desk.
                from modules.notifications.aliases import (
                    ALIAS_ADMIN,
                    ALIAS_MARKETING,
                    ALIAS_SUPPORT,
                    ALIAS_TRANSACTIONAL,
                    REPLY_TO_SUPPORT,
                )
                if event_type.startswith("support."):
                    from_address, reply_to = ALIAS_SUPPORT, None
                elif event_type.startswith("marketing."):
                    from_address, reply_to = ALIAS_MARKETING, None
                elif event_type.startswith("inventory.") or event_type.startswith("admin."):
                    from_address, reply_to = ALIAS_ADMIN, None
                else:
                    from_address, reply_to = ALIAS_TRANSACTIONAL, REPLY_TO_SUPPORT
                subject, html = TEMPLATES[event_type](render_payload, settings.storefront_url)
                delivered = await self.email_provider.send_email(
                    email, subject, html, from_address=from_address, reply_to=reply_to
                )
                if not delivered:
                    raise RuntimeError(f"Email delivery failed for {event_type} to {email}")
            elif email:
                logger.info("email skipped for %s: synthetic/non-deliverable address %s", event_type, email)

        # 2. WhatsApp (optional, env-gated; order, payment, and stock alerts)
        if (
            event_type.startswith("order.")
            or event_type.startswith("payment.")
            or event_type in ("product.back_in_stock", "stock_alert.subscribed")
        ):
            try:
                from modules.notifications.whatsapp import maybe_send_order_whatsapp
                await maybe_send_order_whatsapp(self.session, event_type, payload)
            except Exception:
                logger.warning("whatsapp dispatch failed for %s", event_type, exc_info=True)

        # 2b. Seller copies — the sellers whose items ride on this order get
        # their own branded email (new queue entry, shipped, delivered,
        # cancelled, refunded). Queues outbox events; the worker delivers them.
        if event_type.startswith("order."):
            try:
                from modules.notifications.seller_emails import maybe_queue_seller_order_emails
                await maybe_queue_seller_order_emails(self.session, event_type, payload)
            except Exception:
                logger.warning("seller email dispatch failed for %s", event_type, exc_info=True)

        if event_type.startswith("return."):
            try:
                from modules.notifications.seller_emails import maybe_queue_seller_return_email
                await maybe_queue_seller_return_email(self.session, event_type, payload)
            except Exception:
                logger.warning("seller return email dispatch failed for %s", event_type, exc_info=True)

        # 3. In-app
        if event_type in IN_APP and user_id:
            title_tpl, body_tpl = IN_APP[event_type]
            if event_type in ("order.refund_status", "order.refunded"):
                from core.money import format_inr_paise
                rst = str(payload.get("refund_status") or "PENDING").upper()
                amt = format_inr_paise(payload.get("refund_amount") or 0)
                order_no = payload.get("order_number") or ""
                if rst == "SUCCESS":
                    title_text = "Refund processed"
                    arn = payload.get("refund_arn")
                    body_text = (
                        f"Your refund of {amt} for order {order_no} has been processed"
                        + (f" (Bank ARN: {arn})." if arn else ".")
                    )
                elif rst == "ONHOLD":
                    title_text = "Refund on hold"
                    body_text = f"Your refund of {amt} for order {order_no} is currently on hold with the bank."
                elif rst in ("FAILED", "CANCELLED"):
                    title_text = f"Refund {rst.lower()}"
                    body_text = f"Refund of {amt} for order {order_no} could not be completed. Please contact support."
                else:
                    title_text = "Refund sent to bank"
                    eta = payload.get("estimated_by")
                    eta_str = ""
                    if eta:
                        try:
                            from datetime import datetime as _dt
                            eta_str = f" Expected by {_dt.fromisoformat(str(eta)).strftime('%d %b %Y').lstrip('0')}."
                        except ValueError:
                            eta_str = f" Expected by {eta}."
                    body_text = f"Refund of {amt} for order {order_no} is pending bank processing.{eta_str}"
            else:
                title_text = title_tpl.format(**payload) if "{" in title_tpl else title_tpl
                body_text = body_tpl.format(**payload)
            notif_link = (
                f"/product/{payload['slug']}"
                if event_type in ("stock_alert.subscribed", "product.back_in_stock") and payload.get("slug")
                else "/account/orders"
            )
            notif_data = (
                {"product_id": payload.get("product_id")}
                if event_type in ("stock_alert.subscribed", "product.back_in_stock")
                else {
                    "order_id": payload.get("order_id"),
                    **({"return_id": payload.get("return_id")} if payload.get("return_id") else {}),
                    **({"refund_status": payload.get("refund_status")} if payload.get("refund_status") else {}),
                }
            )
            self.session.add(Notification(
                user_id=str(user_id),
                type=event_type,
                title=title_text,
                body=body_text,
                link=notif_link,
                data=notif_data,
            ))
            await self.session.flush()

    async def _store_business_id(self) -> Optional[str]:
        from core.store import get_store_business_id
        try:
            return await get_store_business_id(self.session)
        except RuntimeError:
            return None

    async def _user_email(self, user_id: str) -> Optional[str]:
        # Notification worker runs unrestricted (root role) in the worker
        # process, so this lookup is allowed.
        res = await self.session.execute(
            text("SELECT email FROM users WHERE id = :uid"), {"uid": user_id}
        )
        return res.scalar()

    async def _order_shipping_name(self, order_id: str) -> Optional[str]:
        res = await self.session.execute(
            text("SELECT shipping_address->>'full_name' FROM orders WHERE id = :oid"),
            {"oid": order_id},
        )
        return res.scalar()

    async def _resolve_deliverable_email(self, payload: dict, user_id: Any) -> Optional[str]:
        from modules.users.profile_sync import is_synthetic_email

        def _usable(val: Any) -> Optional[str]:
            s = str(val or "").strip()
            if not s or is_synthetic_email(s) or s.lower().endswith("@deleted.elektrix.invalid"):
                return None
            return s

        direct = _usable(payload.get("email"))
        if direct:
            return direct
        sa = payload.get("shipping_address")
        if isinstance(sa, dict):
            sa_email = _usable(sa.get("email"))
            if sa_email:
                return sa_email
        if user_id:
            u_email = _usable(await self._user_email(str(user_id)))
            if u_email:
                return u_email
        if payload.get("order_id"):
            o_email = _usable((await self.session.execute(
                text("SELECT shipping_address->>'email' FROM orders WHERE id = :oid"),
                {"oid": str(payload["order_id"])},
            )).scalar())
            if o_email:
                return o_email
        fallback = str(payload.get("email") or "").strip()
        if not fallback and user_id:
            fallback = str((await self._user_email(str(user_id))) or "").strip()
        return fallback or None

    # ------------------------------------------------------------------ #
    # Customer notification center (API)                                   #
    # ------------------------------------------------------------------ #

    async def list_notifications(self, user_id: str, unread_only: bool = False,
                                 limit: int = 30) -> list[Notification]:
        from sqlalchemy import select
        stmt = select(Notification).where(Notification.user_id == user_id)
        if unread_only:
            stmt = stmt.where(Notification.read_at.is_(None))
        stmt = stmt.order_by(Notification.created_at.desc()).limit(limit)
        res = await self.session.execute(stmt)
        return list(res.scalars().all())

    async def unread_count(self, user_id: str) -> int:
        res = await self.session.execute(
            text("SELECT count(*) FROM notifications WHERE user_id = :uid AND read_at IS NULL"),
            {"uid": user_id},
        )
        return res.scalar()

    async def mark_read(self, user_id: str, notification_id: str) -> None:
        res = await self.session.execute(
            text("""
                UPDATE notifications SET read_at = now()
                WHERE id = :nid AND user_id = :uid AND read_at IS NULL
            """),
            {"nid": notification_id, "uid": user_id},
        )
        if res.rowcount == 0:
            raise DomainException("Notification not found", code="NOT_FOUND", status_code=404)
        await self.session.commit()

    async def mark_all_read(self, user_id: str) -> int:
        res = await self.session.execute(
            text("UPDATE notifications SET read_at = now() WHERE user_id = :uid AND read_at IS NULL"),
            {"uid": user_id},
        )
        await self.session.commit()
        return res.rowcount
