"""Payment service — provider-agnostic money handling.

Guarantees:
  - amount is ALWAYS taken from the local order (client-supplied amounts are
    rejected if they mismatch); totals are computed by checkout, never trusted.
  - provider selection via PAYMENT_PROVIDER env (cashfree | mock); mock is
    only usable outside prod.
  - the Easebuzz status API is the source of truth for capture; callbacks and
    client verify requests are never accepted as proof of payment on their own.
  - captures commit reserved inventory and enqueue notifications; failures
    release reservations.
"""
import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.exceptions import DomainException
from core.models import OutboxEvent
from modules.inventory.service import InventoryService
from modules.orders.models import Order, OrderStatus
from modules.orders.repository import OrderRepository
from modules.payments.models import Payment, PaymentStatus, PaymentProvider
from modules.payments.providers.base import BasePaymentProvider
from modules.payments.providers.cashfree import CashfreeProvider
from modules.payments.providers.easebuzz import EasebuzzProvider
from modules.payments.providers.mock import MockProvider
from modules.payments.repository import PaymentRepository
from modules.payments.schemas import PaymentCreate, PaymentResponse, PaginatedPaymentsResponse

logger = logging.getLogger(__name__)


def _compute_refund_eta(created_at_iso: Optional[str], speed: Optional[str], refund_status: Optional[str]) -> Optional[str]:
    st = (refund_status or "").upper()
    if st not in ("PENDING", "ONHOLD", ""):
        return None
    spd = (speed or "").upper()
    if spd == "INSTANT":
        return "Within 24 hours"
    ist = timezone(timedelta(hours=5, minutes=30))
    base_dt: Optional[datetime] = None
    if created_at_iso:
        try:
            base_dt = datetime.fromisoformat(str(created_at_iso).replace("Z", "+00:00"))
        except ValueError:
            base_dt = None
    if base_dt is None:
        base_dt = datetime.now(ist)
    else:
        base_dt = base_dt.astimezone(ist)
    eta_dt = base_dt + timedelta(days=8)
    return f"{eta_dt.day} {eta_dt.strftime('%b %Y')}"


def _normalize_refund_snapshot(
    raw: dict[str, Any],
    *,
    provider_name: str,
    fallback_amount_paise: int = 0,
    fallback_refund_id: Optional[str] = None,
    fallback_note: Optional[str] = None,
) -> dict[str, Any]:
    """Normalize Cashfree REST/webhook or Easebuzz/Mock refund payloads."""
    raw = raw or {}
    raw_status = str(raw.get("refund_status") or raw.get("status") or "").strip().upper()
    if raw_status in ("PROCESSED", "COMPLETED"):
        raw_status = "SUCCESS"
    if not raw_status:
        raw_status = "PENDING"

    speed_obj = raw.get("refund_speed")
    if isinstance(speed_obj, dict):
        speed_val = (
            speed_obj.get("processed")
            or speed_obj.get("accepted")
            or speed_obj.get("requested")
            or raw.get("refund_mode")
            or "STANDARD"
        )
    else:
        speed_val = (
            raw.get("processed_speed")
            or raw.get("requested_speed")
            or speed_obj
            or raw.get("refund_mode")
            or "STANDARD"
        )
    speed_str = str(speed_val).upper() if speed_val else "STANDARD"

    raw_amt = raw.get("refund_amount") if raw.get("refund_amount") is not None else raw.get("amount")
    amt_paise = _amount_str_to_paise(raw_amt) or int(fallback_amount_paise or 0)

    created_at = raw.get("created_at")
    processed_at = raw.get("processed_at")
    refund_id = raw.get("refund_id") or raw.get("id") or fallback_refund_id
    cf_refund_id = str(raw["cf_refund_id"]) if raw.get("cf_refund_id") is not None else None
    desc = raw.get("status_description")
    if not desc and raw_status == "PENDING":
        desc = "Refund sent to the bank for processing."
    elif not desc and raw_status == "SUCCESS":
        desc = "Refund processed successfully."

    return {
        "refund_id": str(refund_id) if refund_id else None,
        "cf_refund_id": cf_refund_id,
        "refund_status": raw_status,
        "status_description": desc,
        "refund_arn": raw.get("refund_arn") or None,
        "refund_amount": amt_paise,
        "refund_currency": str(raw.get("refund_currency") or "INR").upper(),
        "refund_mode": str(raw.get("refund_mode") or speed_str),
        "refund_speed": speed_str,
        "refund_note": raw.get("refund_note") or fallback_note,
        "created_at": str(created_at) if created_at else None,
        "processed_at": str(processed_at) if processed_at else None,
        "estimated_by": _compute_refund_eta(
            str(created_at) if created_at else None, speed_str, raw_status
        ),
        "last_synced_at": datetime.now(timezone.utc).isoformat(),
        "provider": provider_name.lower(),
    }


def _amount_str_to_paise(value: Any) -> Optional[int]:
    """Parse a provider amount string or number ('1499.00') into integer paise.

    Uses Decimal to avoid float truncation (e.g. 19.99 * 100 -> 1998.99999998).
    Returns None when the value is missing/unparseable so callers can skip
    the check instead of failing open."""
    if value is None or value == "":
        return None
    try:
        return int((Decimal(str(value)) * 100).to_integral_value(rounding=ROUND_HALF_UP))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _provider_configured(name: str) -> bool:
    name = (name or "").lower()
    if name == "cashfree":
        return bool(settings.cashfree_client_id and settings.cashfree_client_secret.get_secret_value())
    if name == "easebuzz":
        return bool(settings.easebuzz_merchant_key and settings.easebuzz_salt.get_secret_value())
    if name == "mock":
        return not settings.is_prod
    return False


def get_provider(name: Optional[str] = None) -> BasePaymentProvider:
    """Build a payment provider. `name` overrides PAYMENT_PROVIDER (used when
    the buyer picks the gateway at checkout). Raises RuntimeError when the
    named provider has no keys configured — the router turns that into a
    clean 503 the UI can surface as "choose the other gateway"."""
    chosen = (name or settings.payment_provider or "mock").lower()
    if chosen == "cashfree":
        if not _provider_configured("cashfree"):
            raise RuntimeError("Cashfree is not configured (missing client id/secret)")
        return CashfreeProvider(
            client_id=settings.cashfree_client_id,
            client_secret=settings.cashfree_client_secret.get_secret_value(),
            environment=settings.cashfree_environment,
        )
    if chosen == "easebuzz":
        if not _provider_configured("easebuzz"):
            raise RuntimeError("Easebuzz is not configured (missing merchant key/salt)")
        return EasebuzzProvider(
            merchant_key=settings.easebuzz_merchant_key,
            salt=settings.easebuzz_salt.get_secret_value(),
            environment=settings.easebuzz_environment,
            storefront_url=settings.storefront_url,
        )
    if chosen == "mock":
        if settings.is_prod:
            raise RuntimeError("PAYMENT_PROVIDER=mock is not allowed in production")
        return MockProvider()
    raise RuntimeError(f"Unknown PAYMENT_PROVIDER: {chosen}")



class PaymentService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repository = PaymentRepository(db)
        self.order_repository = OrderRepository(db)
        self.inventory = InventoryService(db)
        self.provider = get_provider()

    async def _get_current_business_id(self) -> str:
        res = await self.db.execute(
            text("SELECT NULLIF(current_setting('app.business_id', true), '')")
        )
        current_b_id = res.scalar()
        if not current_b_id:
            raise DomainException(
                "Tenant context missing or invalid",
                code="UNAUTHORIZED",
                status_code=401
            )
        return str(current_b_id)

    async def _get_current_user_id(self) -> Optional[str]:
        res = await self.db.execute(
            text("SELECT NULLIF(current_setting('app.user_id', true), '')")
        )
        user_id = res.scalar()
        return str(user_id) if user_id else None

    async def _default_gateway(self) -> str:
        """Effective default gateway customers pay through.

        Priority: 1) admin-persisted `default_gateway` (store settings),
        2) env `PAYMENT_PROVIDER` (when it names a configured gateway).
        A named-but-unconfigured env gateway falls back to any configured
        one (Cashfree preferred — the owner default). An explicit env
        `mock` is honored as-is: it's the dev/test signal, and CI must not
        be silently pointed at live gateways.
        """
        admin_default = ""
        try:
            from core.store import get_store_settings
            cfg = await get_store_settings(self.db)
            admin_default = str(cfg.get("default_gateway") or "").lower()
        except Exception:
            admin_default = ""
        if admin_default and _provider_configured(admin_default):
            return admin_default
        env_default = (settings.payment_provider or "mock").lower()
        if _provider_configured(env_default):
            return env_default
        if env_default != "mock":
            # Env named a gateway whose keys are missing — fall back to any
            # configured gateway so customers can still pay.
            for cand in ("cashfree", "easebuzz"):
                if _provider_configured(cand):
                    logger.warning(
                        "PAYMENT_PROVIDER=%s is not configured, falling back to %s",
                        env_default, cand,
                    )
                    return cand
        if env_default == "mock" and settings.is_prod:
            # Production must never run on the mock provider.
            for cand in ("cashfree", "easebuzz"):
                if _provider_configured(cand):
                    return cand
        return env_default  # "mock" in dev/test when nothing is configured

    async def resolve_gateway_for_products(
        self, product_ids: list[str]
    ) -> tuple[str, Optional[str]]:
        """Resolve payment gateway for a list of product IDs using per-category
        overrides first, then the store's _default_gateway()."""
        cat_map: dict[str, str] = {}
        try:
            from core.store import get_store_settings
            cfg = await get_store_settings(self.db)
            raw_map = cfg.get("category_gateways") or {}
            cat_map = {
                str(k).strip().lower(): str(v).strip().lower()
                for k, v in raw_map.items()
                if k and str(v).strip().lower() in ("cashfree", "easebuzz")
            }
        except Exception:
            cat_map = {}

        # Respect explicit PAYMENT_PROVIDER=mock in dev/CI unless an admin default
        # or explicit per-category rule has been saved in business_settings.
        env_default = (settings.payment_provider or "mock").lower()
        default_gw = await self._default_gateway()
        if env_default == "mock" and default_gw == "mock":
            # Only apply category overrides in mock-env if explicitly stored in DB
            has_db_cat_rules = False
            try:
                from core.store import get_store_business_id
                store_id = await get_store_business_id(self.db)
                raw_cfg = (await self.db.execute(
                    text("SELECT config->'store'->'category_gateways' FROM business_settings WHERE business_id = :bid"),
                    {"bid": store_id},
                )).scalar()
                has_db_cat_rules = raw_cfg is not None
            except Exception:
                has_db_cat_rules = False
            if not has_db_cat_rules:
                return "mock", None

        clean_pids = [str(p).strip() for p in product_ids if p and str(p).strip()]
        if cat_map and clean_pids:
            rows = (
                await self.db.execute(
                    text("""
                        SELECT lower(c.slug) AS cat_slug,
                               lower(p1.slug) AS parent_slug,
                               lower(p2.slug) AS grandparent_slug
                        FROM products pr
                        LEFT JOIN categories c ON c.id = pr.category_id
                        LEFT JOIN categories p1 ON p1.id = c.parent_id
                        LEFT JOIN categories p2 ON p2.id = p1.parent_id
                        WHERE pr.id = ANY(CAST(:pids AS text[]))
                    """),
                    {"pids": clean_pids},
                )
            ).mappings().all()
            matched: list[tuple[str, str]] = []
            for row in rows:
                for col in ("cat_slug", "parent_slug", "grandparent_slug"):
                    slug = (row.get(col) or "").strip().lower()
                    if slug and slug in cat_map:
                        gw = cat_map[slug]
                        if _provider_configured(gw):
                            matched.append((gw, slug))
                        break
            if matched:
                # Deterministic preference when a cart mixes overridden categories:
                # prefer a gateway differing from default_gw (e.g. Easebuzz for Fashion).
                for gw, slug in matched:
                    if gw != default_gw:
                        return gw, slug
                return matched[0]

        return default_gw, None

    async def _resolve_gateway_for_order(self, order_id: str) -> str:
        """Resolve gateway from the order's items -> categories, falling back
        to _default_gateway()."""
        rows = (
            await self.db.execute(
                text("SELECT product_id FROM order_items WHERE order_id = :oid"),
                {"oid": str(order_id)},
            )
        ).scalars().all()
        gw, _ = await self.resolve_gateway_for_products([str(r) for r in rows if r])
        return gw

    # ------------------------------------------------------------------ #
    # Initiation                                                          #
    # ------------------------------------------------------------------ #

    async def initiate_payment(self, payment_in: PaymentCreate, current_user_id: Optional[str] = None) -> Payment:
        business_id = await self._get_current_business_id()
        user_id = current_user_id or await self._get_current_user_id() or "system"

        # 1. Idempotency
        existing = await self.repository.get_by_idempotency_key(payment_in.idempotency_key)
        if existing:
            return existing

        # 2. Order must exist, belong to this tenant, be awaiting payment,
        #    and belong to the requesting customer. A PAYMENT_FAILED order
        #    is retryable within its 2-hour window.
        order = await self.order_repository.get_by_id(payment_in.order_id)
        if not order:
            raise DomainException("Order not found", code="NOT_FOUND", status_code=404)

        if order.status == OrderStatus.PAYMENT_FAILED:
            from modules.orders.service import OrderService
            await OrderService(self.db).apply_payment_window(order)
            if order.status == OrderStatus.CANCELLED:
                raise DomainException(
                    "The payment retry window for this order has expired. Please reorder the items.",
                    code="PAYMENT_WINDOW_EXPIRED", status_code=409,
                )
            if order.stock_released_at is not None:
                # Stock went back to the pool after 30 minutes — try to take
                # it again; if someone else bought it, the buyer reorders.
                from sqlalchemy import select as _select
                from modules.orders.models import OrderItem
                items_res = await self.db.execute(
                    _select(OrderItem).where(OrderItem.order_id == order.id)
                )
                try:
                    await self.inventory.reserve_for_order(order, list(items_res.scalars().all()))
                except DomainException as exc:
                    if exc.code == "OUT_OF_STOCK":
                        raise DomainException(
                            "Some items in this order are sold out. You can reorder them from the order page while stock lasts.",
                            code="STOCK_SOLD_OUT", status_code=409,
                        )
                    raise
                order.stock_released_at = None

            # The buyer is actively retrying — the order is awaiting payment
            # again.
            order.status = OrderStatus.PENDING
            await self.order_repository.update(order)

        if order.status != OrderStatus.PENDING:
            raise DomainException(
                f"Order is not awaiting payment (status={order.status.value})",
                code="BAD_REQUEST", status_code=400,
            )

        # 3. Resume an ACTIVE payment session when one exists: a buyer who
        #    accidentally closed the gateway and taps retry must land back in
        #    the SAME session — never a second transaction for one order.
        active = await self.repository.get_active_for_order(order.id)
        requested_name = (
            payment_in.provider.value.lower()
            if payment_in.provider != PaymentProvider.MOCK
            else await self._resolve_gateway_for_order(str(order.id))
        )
        if payment_in.provider == PaymentProvider.MOCK and active:
            # No explicit gateway choice (e.g. the /pay retry page): resume the
            # buyer's existing session on ITS provider, never the env default.
            requested_name = active.provider.value.lower()
        if requested_name != "mock" and not _provider_configured(requested_name):
            # The requested/default gateway is currently unavailable (no keys).
            # Fall back to the effective default so the customer can still pay.
            fallback = await self._default_gateway()
            if fallback != "mock" and _provider_configured(fallback):
                logger.warning(
                    "gateway %s unavailable, falling back to default %s",
                    requested_name, fallback,
                )
                requested_name = fallback
            else:
                # No gateway configured at all — nothing to fall back to.
                raise DomainException(
                    "Online payment is not available right now. Please try Cash on Delivery or retry shortly.",
                    code="PROVIDER_UNAVAILABLE", status_code=503,
                )
        if active and active.id != getattr(payment_in, "id", None):
            meta = active.metadata_info or {}
            active_provider = active.provider.value.lower()
            if active_provider != requested_name:
                # The buyer switched gateways on retry — the old session is
                # meaningless for the new provider. Retire it and start fresh.
                await self.repository.update_status(
                    active.id, PaymentStatus.FAILED, active.provider_payment_id
                )
                await self.repository.log_event(
                    active.id, "payment_superseded",
                    {"reason": f"provider switched to {requested_name}"},
                )
                active = None
            # Reconcile with the gateway BEFORE reopening: the gateway session
            # may already have succeeded without our callback/webhook arriving,
            # or already be dead.
            elif active_provider in ("cashfree", "easebuzz") and active.status in (
                PaymentStatus.CREATED, PaymentStatus.PENDING
            ):
                try:
                    outcome = await self.reconcile_payment(active)
                except Exception as exc:
                    logger.warning("reconcile on resume failed payment=%s: %s", active.id, exc)
                    outcome = "pending"
                if outcome == "captured":
                    raise DomainException("Payment already completed", code="ALREADY_PAID", status_code=409)
                if outcome == "failed":
                    active = None  # fall through to a fresh attempt below
            if active and active.status in (PaymentStatus.CREATED, PaymentStatus.PENDING):
                meta = active.metadata_info or {}
                if meta.get("checkout_url") or meta.get("payment_session_id") or active.provider_order_id:
                    await self.repository.log_event(
                        active.id, "payment_session_resumed",
                        {"idempotency_key": payment_in.idempotency_key},
                    )
                    await self.db.commit()
                    return active
            # Active but never reached the gateway (no session data) — retire
            # it and fall through to a fresh attempt.
            await self.repository.update_status(
                active.id, PaymentStatus.FAILED, active.provider_payment_id
            )
            await self.repository.log_event(
                active.id, "payment_superseded", {"reason": "sessionless active payment"}
            )
        if user_id != "system" and str(order.user_id) != str(user_id):
            raise DomainException("Not your order", code="FORBIDDEN", status_code=403)

        # 3. Amount integrity: server-side total wins, always.
        if payment_in.amount is not None and payment_in.amount != order.total:
            raise DomainException(
                f"Payment amount mismatch: order total is {order.total} paise",
                code="AMOUNT_MISMATCH", status_code=400,
            )
        if payment_in.amount is None:
            payment_in = payment_in.model_copy(update={"amount": order.total})
        # Provider choice: resolved above into `requested_name` — the
        # admin-default gateway when the buyer didn't pick (now always the
        # case: the chooser is gone), with a configured-gateway fallback.
        chosen = requested_name
        self.provider = get_provider(chosen)
        payment_in = payment_in.model_copy(
            update={"provider": PaymentProvider(self.provider.name.upper())}
        )

        # 4. Provider order (external call — runs on its own, no DB locks held)
        # Real customer details for the gateway (Easebuzz shows them on the
        # hosted page and in the merchant dashboard): name/phone come from the
        # order's shipping-address snapshot, email from the buyer's account.
        from sqlalchemy import select as _select
        from modules.users.models import User as _User

        ship = order.shipping_address or {}
        buyer_email = ""
        if order.user_id:
            buyer_email = (
                await self.db.execute(
                    _select(_User.email).where(_User.id == order.user_id)
                )
            ).scalar() or ""
        notes = (payment_in.metadata or {}) | {
            "order_id": str(payment_in.order_id),
            "order_number": order.order_number or "",
            "business_id": business_id,
            "firstname": str(ship.get("full_name") or "").strip()[:50] or "Customer",
            "email": buyer_email.strip() or "customer@elektrix.in",
            "phone": str(ship.get("phone") or "").strip()[:15] or "9999999999",
        }
        if order.user_id:
            notes["user_id"] = str(order.user_id)
        provider_order = await self.provider.create_order(
            amount=order.total,
            currency=payment_in.currency or order.currency,
            receipt=str(payment_in.order_id),
            notes=notes,
        )
        if not provider_order or "id" not in provider_order:
            raise DomainException(
                "Failed to create order with payment provider",
                code="PAYMENT_FAILED", status_code=502,
            )

        meta = payment_in.metadata or {}
        # Cashfree-specific
        if "payment_session_id" in provider_order:
            meta["payment_session_id"] = provider_order["payment_session_id"]
        # EaseBuzz-specific
        if "access_key" in provider_order:
            meta["access_key"] = provider_order["access_key"]
            meta["checkout_url"] = provider_order.get("checkout_url", "")
            meta["txnid"] = provider_order.get("txnid", "")
            meta["easebuzz_productinfo"] = provider_order.get("productinfo", "")
            meta["easebuzz_firstname"] = provider_order.get("firstname", "")
            meta["easebuzz_email"] = provider_order.get("email", "")

        # 5. Local payment record
        payment = await self.repository.create(
            payment_in=payment_in.model_copy(update={"metadata": meta}),
            business_id=business_id,
            user_id=str(order.user_id),
            provider_order_id=provider_order["id"],
        )
        await self.repository.log_event(
            payment_id=payment.id,
            event_type="payment_initiated",
            payload={"provider_order_id": provider_order["id"], "amount": order.total},
        )
        await self.db.commit()
        return await self.repository.get_by_id(payment.id)

    # ------------------------------------------------------------------ #
    # Capture (client verify) — idempotent, same logic as the webhook      #
    # ------------------------------------------------------------------ #

    async def verify_and_capture(
        self,
        payment_id: str,
        provider_payment_id: str,
        provider_signature: str = "",
        provider_order_id: str | None = None,
    ) -> Payment:
        payment = await self.repository.get_by_id(payment_id)
        if not payment:
            raise DomainException("Payment not found", code="NOT_FOUND", status_code=404)
        if payment.status == PaymentStatus.SUCCESS:
            return payment
        if payment.status not in (PaymentStatus.CREATED, PaymentStatus.PENDING):
            raise DomainException(
                f"Payment already {payment.status.value}", code="BAD_REQUEST", status_code=400
            )

        # Ownership: customers may only verify their own payments
        current_user = await self._get_current_user_id()
        if current_user and str(payment.user_id) != current_user:
            is_staff = await self._is_staff()
            if not is_staff:
                raise DomainException("Not your payment", code="FORBIDDEN", status_code=403)

        # Provider-specific verification — always through the gateway the
        # buyer actually paid on (stored on the payment), never the env default.
        payment_provider = get_provider(payment.provider.value.lower())
        if payment_provider.name == "cashfree":
            # For Cashfree, verify by fetching payment status from Cashfree API
            # using the Cashfree order ID (from provider_order_id or stored in payment)
            cf_order_id = provider_order_id or payment.provider_order_id
            if not cf_order_id:
                raise DomainException("Missing provider order ID", code="BAD_REQUEST", status_code=400)

            cf_payment = await payment_provider.verify_payment_by_order(cf_order_id)
            if not cf_payment:
                raise DomainException(
                    "Cashfree payment not yet confirmed",
                    code="PAYMENT_PENDING",
                    status_code=409,
                )

            payment_status = str(cf_payment.get("payment_status") or "").upper()
            cf_pid_raw = cf_payment.get("cf_payment_id")
            cf_pid_str = str(cf_pid_raw) if cf_pid_raw is not None else ""
            if payment_status in ("FAILED", "USER_DROPPED", "CANCELLED", "VOID"):
                await self._fail(
                    payment,
                    cf_payment.get("payment_message") or f"cashfree_{payment_status.lower()}",
                    cf_pid_str,
                )
                raise DomainException(f"Payment not successful: {payment_status}", code="BAD_REQUEST", status_code=400)
            if payment_status != "SUCCESS":
                # Pending / in-flight UPI/netbanking attempt — leave payment open
                # so the webhook, polling, or reconcile can capture once settled.
                raise DomainException(
                    f"Cashfree payment not yet confirmed (status={payment_status or 'unknown'})",
                    code="PAYMENT_PENDING",
                    status_code=409,
                )

            # Settled amount must match the local total (Cashfree reports major units)
            settled_paise = _amount_str_to_paise(cf_payment.get("payment_amount"))
            if settled_paise is not None and settled_paise != payment.amount:
                await self.repository.log_event(
                    payment_id, "cashfree_settled_amount_mismatch",
                    {"settled_paise": settled_paise, "expected_paise": payment.amount},
                )
                await self.db.commit()
                raise DomainException(
                    "Settled amount does not match the order total",
                    code="BAD_REQUEST", status_code=400,
                )
            provider_payment_id = cf_pid_str or str(provider_payment_id or cf_order_id)
        elif payment_provider.name == "easebuzz":
            # Easebuzz: the status API is the ONLY source of truth. Client-
            # supplied signatures/hashes prove nothing (the salt must be
            # assumed known), so this path never captures from client input.
            txnid = (payment.metadata_info or {}).get("txnid", "") or provider_order_id
            if not txnid:
                raise DomainException(
                    "Missing Easebuzz txnid for verification",
                    code="BAD_REQUEST", status_code=400,
                )
            fetched = await payment_provider.fetch_payment(txnid)
            provider_status = str(fetched.get("status", "")).upper()
            if provider_status == "SUCCESS":
                settled = fetched.get("raw", {}) or {}
                settled_paise = _amount_str_to_paise(settled.get("amount"))
                if settled_paise is not None and settled_paise != payment.amount:
                    await self.repository.log_event(
                        payment_id, "easebuzz_settled_amount_mismatch",
                        {"settled_paise": settled_paise, "expected_paise": payment.amount},
                    )
                    await self.db.commit()
                    raise DomainException(
                        "Settled amount does not match the order total",
                        code="BAD_REQUEST", status_code=400,
                    )
                provider_payment_id = settled.get("easepayid") or txnid
                return await self._capture(payment, provider_payment_id, source="easebuzz_status_api")
            if provider_status in ("FAILED", "FAILURE", "BOUNCED") or provider_status.startswith("USERCANCEL"):
                return await self._fail(
                    payment, f"easebuzz_{provider_status.lower()}", txnid
                )
            # Pending / unknown / unverifiable: leave state untouched — the
            # webhook or a later verification will resolve it. Never trust
            # the client's claim.
            raise DomainException(
                f"Easebuzz payment not confirmed by status API (status={provider_status or 'unknown'})",
                code="PAYMENT_PENDING", status_code=409,
            )
        else:
            # Signature verification for mock/legacy providers
            payload = f"{payment.provider_order_id}|{provider_payment_id}"
            is_valid = await payment_provider.verify_signature(payload, provider_signature)
            if not is_valid:
                # Route through _fail so the order lands in PAYMENT_FAILED
                # with its stock held for the 2-hour retry window (same as
                # every other failure path) instead of releasing immediately.
                await self._fail(payment, "signature_verification_failed", provider_payment_id)
                raise DomainException(
                    "Payment signature verification failed", code="BAD_REQUEST", status_code=400
                )

        return await self._capture(payment, provider_payment_id, source="client_verify")

    async def _is_staff(self) -> bool:
        res = await self.db.execute(
            text("SELECT NULLIF(current_setting('app.role', true), '')")
        )
        return res.scalar() in ("staff", "owner", "platform_admin")

    @staticmethod
    def _is_auto_expired_order(order: Order) -> bool:
        """True only when an order was automatically cancelled by the payment window
        expiry job (never when manually cancelled by customer or staff)."""
        if order.status != OrderStatus.CANCELLED:
            return False
        notes = order.notes or ""
        return (
            "[unpaid order expired" in notes
            or "[payment retry window expired" in notes
        )

    async def _reserve_if_released(self, order: Order, order_items: list) -> bool:
        """Re-reserve released stock inside a savepoint before committing sale."""
        if order.stock_committed or order.stock_released_at is None:
            return True
        try:
            async with self.db.begin_nested():
                await self.inventory.reserve_for_order(order, order_items)
            order.stock_released_at = None
            return True
        except DomainException as exc:
            if exc.code == "OUT_OF_STOCK":
                return False
            raise

    async def _capture(
        self,
        payment: Payment,
        provider_payment_id: str,
        source: str,
        *,
        allow_restore_expired: bool = False,
    ) -> Payment:
        """Idempotent capture transition: payment SUCCESS, order CONFIRMED,
        reserved stock committed, notification enqueued."""
        provider_pid_str = str(provider_payment_id) if provider_payment_id else ""
        fresh = await self.repository.get_by_id(payment.id)
        order = await self.order_repository.get_by_id(payment.order_id)

        can_confirm_order = bool(
            order and (
                order.status in (OrderStatus.PENDING, OrderStatus.PAYMENT_FAILED)
                or (allow_restore_expired and self._is_auto_expired_order(order))
            )
        )
        if fresh.status == PaymentStatus.SUCCESS and not can_confirm_order:
            return fresh

        if fresh.status != PaymentStatus.SUCCESS:
            await self.repository.update_status(
                payment_id=payment.id,
                status=PaymentStatus.SUCCESS,
                provider_payment_id=provider_pid_str or fresh.provider_payment_id,
            )
            await self.repository.log_event(
                payment_id=payment.id,
                event_type="payment_captured",
                payload={"provider_payment_id": provider_pid_str, "source": source},
            )

        if order and can_confirm_order:
            from modules.orders.models import OrderItem
            from sqlalchemy import select as _select

            items_res = await self.db.execute(
                _select(OrderItem).where(OrderItem.order_id == order.id)
            )
            order_items = list(items_res.scalars().all())
            was_expired = self._is_auto_expired_order(order)

            reserved_ok = await self._reserve_if_released(order, order_items)
            if was_expired and not reserved_ok:
                order.notes = (
                    (order.notes or "").strip()
                    + "\n[payment verified from gateway after expiry — OUT OF STOCK, refund required]"
                )
                await self.order_repository.update(order)
                await self.repository.log_event(
                    payment_id=payment.id,
                    event_type="payment_captured_expired_out_of_stock",
                    payload={"provider_payment_id": provider_pid_str, "source": source},
                )
                await self.db.commit()
                return await self.repository.get_by_id(payment.id)

            order.status = OrderStatus.CONFIRMED
            if was_expired:
                order.notes = (
                    (order.notes or "").strip()
                    + "\n[payment verified from gateway — order restored]"
                )
            elif not reserved_ok:
                order.notes = (
                    (order.notes or "").strip()
                    + "\n[payment captured after stock release — review inventory]"
                )
            await self.order_repository.update(order)
            if reserved_ok:
                await self.inventory.commit_for_order(order)

            # Fetch user info for the confirmation email, falling back to shipping_address if needed
            from modules.users.profile_sync import is_placeholder_name, is_synthetic_email, split_full_name

            res = await self.db.execute(
                text("SELECT email, first_name FROM users WHERE id = :uid"),
                {"uid": str(order.user_id)},
            )
            user_row = res.mappings().first()
            user_email = user_row["email"] if user_row else None
            user_first_name = user_row["first_name"] if user_row else None
            sa = order.shipping_address if isinstance(order.shipping_address, dict) else {}
            if is_synthetic_email(user_email) and sa.get("email") and not is_synthetic_email(sa.get("email")):
                user_email = str(sa["email"]).strip().lower()
            if is_placeholder_name(user_first_name) and sa.get("full_name") and not is_placeholder_name(sa.get("full_name")):
                user_first_name, _ = split_full_name(str(sa["full_name"]))

            # Payment email FIRST, then the order-confirmation email: the outbox
            # worker dispatches in event order, so payment.captured is emitted
            # before order.created.
            self.db.add(OutboxEvent(
                tenant_id=order.business_id,
                type="payment.captured",
                payload={
                    "order_id": str(order.id),
                    "order_number": order.order_number,
                    "user_id": str(order.user_id),
                    "payment_id": str(payment.id),
                    "amount": payment.amount,
                    "provider_payment_id": provider_pid_str,
                    "payment_gateway": payment.provider.value.lower() if payment.provider else "",
                },
            ))

            # "Order Confirmed" email for ONLINE payments fires here (not at checkout)
            self.db.add(OutboxEvent(
                tenant_id=order.business_id,
                type="order.created",
                payload={
                    "order_id": str(order.id),
                    "order_number": order.order_number,
                    "user_id": str(order.user_id),
                    "email": user_email,
                    "first_name": user_first_name,
                    "total": order.total,
                    "amount": payment.amount,
                    "provider_payment_id": provider_pid_str,
                    "payment_gateway": payment.provider.value.lower() if payment.provider else "",
                    "payment_method": "ONLINE",
                    "items": [
                        {"name": oi.product_name, "qty": oi.quantity, "unit_price": oi.unit_price}
                        for oi in order_items
                    ],
                    "shipping_address": order.shipping_address,
                },
            ))
        elif order and order.status in (OrderStatus.CANCELLED, OrderStatus.REFUNDED):
            await self.repository.log_event(
                payment_id=payment.id,
                event_type="payment_captured_on_terminal_order",
                payload={"order_status": order.status.value, "source": source},
            )

        await self.db.commit()
        return await self.repository.get_by_id(payment.id)

    async def _fail(self, payment: Payment, reason: str, provider_payment_id: Optional[str] = None) -> Payment:
        fresh = await self.repository.get_by_id(payment.id)
        if fresh.status not in (PaymentStatus.CREATED, PaymentStatus.PENDING):
            return fresh

        await self.repository.update_status(payment.id, PaymentStatus.FAILED, provider_payment_id)
        await self.repository.log_event(
            payment.id, "payment_failed", {"reason": reason},
        )
        order = await self.order_repository.get_by_id(payment.order_id)
        if order and order.status in (OrderStatus.PENDING, OrderStatus.PAYMENT_FAILED):
            if order.status == OrderStatus.PENDING:
                order.status = OrderStatus.PAYMENT_FAILED
            order.notes = (order.notes or "") + f"\n[payment failed: {reason}]".strip()
            await self.order_repository.update(order)
            # Stock intentionally STAYS reserved: the buyer has a 2-hour
            # retry window (see OrderService.apply_payment_window — stock
            # returns to the pool after 30 minutes, the order is cancelled
            # after 2 hours). FLASH-SALE items are the exception: their
            # stock goes straight back on sale — no hold, ever.
            from sqlalchemy import select as _select
            from modules.orders.models import OrderItem
            from modules.products.models import Product
            items_res = await self.db.execute(
                _select(OrderItem).where(OrderItem.order_id == order.id)
            )
            ordered_ids = [i.product_id for i in items_res.scalars().all()]
            if ordered_ids:
                flash_res = await self.db.execute(
                    _select(Product.id).where(
                        Product.id.in_(ordered_ids), Product.is_flash_sale.is_(True)
                    ).limit(1)
                )
                if flash_res.first() is not None:
                    await self.inventory.release_for_order(order)
                    order.stock_released_at = datetime.now(timezone.utc)
                    await self.order_repository.update(order)
            self.db.add(OutboxEvent(
                tenant_id=order.business_id,
                type="payment.failed",
                payload={
                    "order_id": str(order.id),
                    "order_number": order.order_number,
                    "user_id": str(order.user_id),
                    "amount": order.total,
                    "total": order.total,
                    "reason": reason,
                },
            ))
        await self.db.commit()
        return await self.repository.get_by_id(payment.id)

    async def record_client_failure(
        self, payment_id: str, reason: str, user_id: str
    ) -> PaymentResponse:
        payment = await self.repository.get_by_id(payment_id)
        if not payment:
            raise DomainException("Payment not found", code="NOT_FOUND", status_code=404)
        if str(payment.user_id) != str(user_id):
            raise DomainException("Payment does not belong to user", code="FORBIDDEN", status_code=403)
        if payment.status in (PaymentStatus.SUCCESS, PaymentStatus.REFUNDED):
            return payment
        # Reconcile with gateway first so a delayed client dismissal never fails
        # a payment that already succeeded on Cashfree/Easebuzz.
        if payment.provider.value.lower() in ("cashfree", "easebuzz"):
            try:
                if await self.reconcile_payment(payment) == "captured":
                    return await self.repository.get_by_id(payment.id)
            except Exception as exc:
                logger.warning("reconcile on client failure check failed payment=%s: %s", payment.id, exc)
        return await self._fail(payment, reason)

    # ------------------------------------------------------------------ #
    # Refunds (staff)                                                     #
    # ------------------------------------------------------------------ #

    async def refund_payment(
        self,
        payment_id: str,
        refund_amount: Optional[int] = None,
        reason: Optional[str] = None,
        *,
        restock_items: Optional[list[tuple[str, int]]] = None,
        mark_order_refunded: bool = True,
        emit_order_refunded: bool = True,
        commit: bool = True,
    ) -> Payment:
        # Lock the payment row to serialize concurrent refund attempts and check
        # cumulative partial refunds safely.
        lock_res = await self.db.execute(
            text("SELECT id FROM payments WHERE id = :pid FOR UPDATE"),
            {"pid": str(payment_id)},
        )
        if not lock_res.first():
            raise DomainException("Payment not found", code="NOT_FOUND", status_code=404)

        payment = await self.repository.get_by_id(payment_id)
        if not payment:
            raise DomainException("Payment not found", code="NOT_FOUND", status_code=404)
        if payment.status != PaymentStatus.SUCCESS:
            raise DomainException(
                f"Cannot refund payment in status {payment.status.value}. Only CAPTURED payments can be refunded.",
                code="BAD_REQUEST", status_code=400,
            )

        already_refunded = int((await self.db.execute(
            text(
                "SELECT COALESCE(SUM((payload->>'refund_amount')::bigint), 0) "
                "FROM payment_events WHERE payment_id = :pid AND event_type = 'payment_refunded'"
            ),
            {"pid": str(payment_id)},
        )).scalar() or 0)

        target_amount = refund_amount if refund_amount is not None else max(payment.amount - already_refunded, 0)
        if target_amount <= 0:
            raise DomainException("Refund amount must be positive", code="BAD_REQUEST", status_code=400)
        if already_refunded + target_amount > payment.amount:
            raise DomainException("Refund exceeds payment amount", code="BAD_REQUEST", status_code=400)

        is_full_settlement = (already_refunded + target_amount) >= payment.amount
        order = await self.order_repository.get_by_id(payment.order_id)

        # For full settlement, transition SUCCESS -> REFUNDED before external
        # call; revert to SUCCESS if provider call fails.
        if is_full_settlement and not await self.repository.claim_refund(payment_id):
            raise DomainException(
                "Payment already refunded or refund in progress",
                code="CONFLICT", status_code=409,
            )
        refund_snapshot: Optional[dict[str, Any]] = None
        refund_id = None
        try:
            # Cashfree requires the order id (provider_order_id), not the payment id.
            if payment.provider_payment_id:
                provider_amt = None if (refund_amount is None and already_refunded == 0) else target_amount
                pname = payment.provider.value.lower()
                provider_refund = await get_provider(pname).refund(
                    payment.provider_payment_id,
                    amount=provider_amt,
                    provider_order_id=payment.provider_order_id,
                )
                refund_id = provider_refund.get("id") or provider_refund.get("refund_id")
                refund_snapshot = _normalize_refund_snapshot(
                    provider_refund,
                    provider_name=pname,
                    fallback_amount_paise=target_amount,
                    fallback_refund_id=refund_id,
                    fallback_note=reason,
                )
            else:
                refund_snapshot = _normalize_refund_snapshot(
                    {"refund_status": "PENDING", "refund_amount": target_amount / 100.0},
                    provider_name=payment.provider.value.lower() if payment.provider else "online",
                    fallback_amount_paise=target_amount,
                    fallback_note=reason,
                )
        except Exception:
            if is_full_settlement:
                await self.repository.update_status(payment_id, PaymentStatus.SUCCESS)
                await self.db.commit()
            raise

        if refund_snapshot:
            new_meta = {**(payment.metadata_info or {}), "refund": refund_snapshot}
            payment.metadata_info = new_meta
            await self.db.execute(
                text(
                    "UPDATE payments SET metadata_info = CAST(:meta AS jsonb), updated_at = now() WHERE id = :pid"
                ),
                {"meta": json.dumps(new_meta), "pid": str(payment_id)},
            )

        await self.repository.log_event(
            payment_id=payment_id,
            event_type="payment_refunded",
            payload={
                "refund_amount": target_amount,
                "reason": reason,
                "provider_refund_id": refund_id,
                **(
                    {
                        "refund_status": refund_snapshot.get("refund_status"),
                        "cf_refund_id": refund_snapshot.get("cf_refund_id"),
                        "refund_arn": refund_snapshot.get("refund_arn"),
                        "status_description": refund_snapshot.get("status_description"),
                        "estimated_by": refund_snapshot.get("estimated_by"),
                    }
                    if refund_snapshot
                    else {}
                ),
            },
        )

        if order:
            if mark_order_refunded and is_full_settlement:
                order.status = OrderStatus.REFUNDED
                await self.order_repository.update(order)
            if restock_items is not None:
                if order.stock_committed:
                    for prod_id, qty in restock_items:
                        await self.inventory.restock_item_for_order(
                            order, prod_id, qty, note=reason
                        )
            elif order.stock_committed:
                await self.inventory.restock_for_order(order)
            if emit_order_refunded:
                snap = refund_snapshot or {}
                self.db.add(OutboxEvent(
                    tenant_id=order.business_id,
                    type="order.refunded",
                    payload={
                        "order_id": str(order.id),
                        "order_number": order.order_number,
                        "user_id": str(order.user_id),
                        "refund_amount": target_amount,
                        "reason": reason,
                        "refund_id": snap.get("refund_id") or refund_id,
                        "cf_refund_id": snap.get("cf_refund_id"),
                        "refund_status": snap.get("refund_status") or "PENDING",
                        "status_description": snap.get("status_description"),
                        "refund_arn": snap.get("refund_arn"),
                        "refund_speed": snap.get("refund_speed"),
                        "created_at": snap.get("created_at"),
                        "processed_at": snap.get("processed_at"),
                        "estimated_by": snap.get("estimated_by"),
                        "provider": snap.get("provider"),
                    },
                ))

        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
        return await self.repository.get_by_id(payment_id)

    # ------------------------------------------------------------------ #
    # Reads                                                               #
    # ------------------------------------------------------------------ #

    async def get_payment(self, payment_id: str) -> Payment:
        payment = await self.repository.get_by_id(payment_id)
        if not payment:
            raise DomainException("Payment not found", code="NOT_FOUND", status_code=404)
        return payment

    async def list_payments(
        self,
        order_id: Optional[str] = None,
        status: Optional[PaymentStatus] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> PaginatedPaymentsResponse:
        items, total = await self.repository.list_payments(
            order_id=order_id, status=status, page=page, page_size=page_size
        )
        has_next = (page * page_size) < total
        has_prev = page > 1
        return PaginatedPaymentsResponse(
            items=items, total=total, page=page, page_size=page_size,
            has_next=has_next, has_prev=has_prev,
        )

    # ------------------------------------------------------------------ #
    # Gateway Reconciliation (Cashfree + Easebuzz)                        #
    # ------------------------------------------------------------------ #

    async def reconcile_payment(
        self, payment: Payment, *, allow_restore_expired: bool = False
    ) -> str:
        """Query the payment's gateway directly and synchronize local state.

        Returns one of: "captured" | "failed" | "pending" | "skipped".
        """
        if payment.status == PaymentStatus.SUCCESS:
            if allow_restore_expired:
                order = await self.order_repository.get_by_id(payment.order_id)
                if order and self._is_auto_expired_order(order):
                    await self._capture(
                        payment,
                        str(payment.provider_payment_id or payment.provider_order_id or ""),
                        source=f"{payment.provider.value.lower()}_reconcile",
                        allow_restore_expired=True,
                    )
            return "captured"
        if payment.status == PaymentStatus.REFUNDED:
            return "skipped"

        pname = payment.provider.value.lower()
        if pname == "cashfree":
            if not payment.provider_order_id:
                return "skipped"
            cf_payment = await get_provider("cashfree").verify_payment_by_order(
                payment.provider_order_id
            )
            if not cf_payment:
                return "pending"
            pstatus = str(cf_payment.get("payment_status") or "").upper()
            cf_pid = str(cf_payment.get("cf_payment_id") or "")
            if pstatus == "SUCCESS":
                settled_paise = _amount_str_to_paise(cf_payment.get("payment_amount"))
                if settled_paise is not None and settled_paise != payment.amount:
                    await self.repository.log_event(
                        payment.id,
                        "cashfree_settled_amount_mismatch",
                        {"settled_paise": settled_paise, "expected_paise": payment.amount},
                    )
                    await self.db.commit()
                    return "pending"
                await self._capture(
                    payment,
                    cf_pid or payment.provider_order_id,
                    source="cashfree_status_api",
                    allow_restore_expired=allow_restore_expired,
                )
                return "captured"
            if pstatus in ("FAILED", "USER_DROPPED", "CANCELLED", "VOID") and payment.status in (
                PaymentStatus.CREATED, PaymentStatus.PENDING
            ):
                await self._fail(
                    payment,
                    cf_payment.get("payment_message") or f"cashfree_{pstatus.lower()}",
                    cf_pid or None,
                )
                return "failed"
            return "pending"

        if pname == "easebuzz":
            txnid = (payment.metadata_info or {}).get("txnid", "") or payment.provider_order_id
            if not txnid:
                return "skipped"
            fetched = await get_provider("easebuzz").fetch_payment(txnid)
            g_status = str(fetched.get("status", "")).upper()
            if g_status == "SUCCESS":
                settled = fetched.get("raw", {}) or {}
                settled_paise = _amount_str_to_paise(settled.get("amount"))
                if settled_paise is not None and settled_paise != payment.amount:
                    await self.repository.log_event(
                        payment.id,
                        "easebuzz_settled_amount_mismatch",
                        {"settled_paise": settled_paise, "expected_paise": payment.amount},
                    )
                    await self.db.commit()
                    return "pending"
                await self._capture(
                    payment,
                    str(settled.get("easepayid") or txnid),
                    source="easebuzz_status_api",
                    allow_restore_expired=allow_restore_expired,
                )
                return "captured"
            if (
                g_status in ("FAILED", "FAILURE", "BOUNCED") or g_status.startswith("USERCANCEL")
            ) and payment.status in (PaymentStatus.CREATED, PaymentStatus.PENDING):
                await self._fail(payment, f"gateway_{g_status.lower()}", txnid)
                return "failed"
            return "pending"

        return "skipped"

    async def reconcile_order_payments(
        self,
        order_id: str,
        *,
        allow_restore_expired: bool = False,
        include_failed: bool = False,
    ) -> dict:
        """Check every non-terminal (and optionally failed/expired) Payment for
        an order against its gateway and return the resulting order state."""
        order = await self.order_repository.get_by_id(order_id)
        if not order:
            raise DomainException("Order not found", code="NOT_FOUND", status_code=404)

        current_user = await self._get_current_user_id()
        if current_user and str(order.user_id) != current_user:
            if not await self._is_staff():
                raise DomainException("Not your order", code="FORBIDDEN", status_code=403)

        from sqlalchemy import select as _select
        stmt = (
            _select(Payment)
            .where(Payment.order_id == str(order.id))
            .order_by(Payment.created_at.desc())
        )
        payments = list((await self.db.execute(stmt)).scalars().all())

        last_outcome = "skipped"
        for pmt in payments:
            if pmt.status == PaymentStatus.REFUNDED:
                continue
            if pmt.status == PaymentStatus.FAILED and not (include_failed or allow_restore_expired):
                continue
            if pmt.status in (PaymentStatus.CANCELLED, PaymentStatus.EXPIRED) and not allow_restore_expired:
                continue
            try:
                outcome = await self.reconcile_payment(
                    pmt, allow_restore_expired=allow_restore_expired
                )
            except Exception as exc:
                logger.warning("reconcile_order_payments error payment=%s: %s", pmt.id, exc)
                outcome = "pending"
            last_outcome = outcome
            if outcome == "captured":
                break

        refreshed = await self.order_repository.get_by_id(order.id)
        return {
            "order_id": str(order.id),
            "order_number": order.order_number,
            "order_status": refreshed.status.value if refreshed else order.status.value,
            "reconciled": last_outcome,
        }

    # ------------------------------------------------------------------ #
    # Refund status sync (Cashfree REST & REFUND_STATUS_WEBHOOK)          #
    # ------------------------------------------------------------------ #

    async def _apply_refund_snapshot(
        self,
        payment: Payment,
        snapshot: dict[str, Any],
        *,
        source: str,
        emit_notification: bool = True,
        notify_on_initial: bool = True,
    ) -> dict[str, Any]:
        """Persist normalized refund snapshot onto payment metadata and emit a
        deduped `order.refund_status` outbox event when status changes or on
        initial backfill."""
        meta = dict(payment.metadata_info or {})
        prev = meta.get("refund") if isinstance(meta.get("refund"), dict) else None
        prev_status = (prev.get("refund_status") or "").upper() if prev else ""
        prev_arn = (prev.get("refund_arn") or "") if prev else ""

        new_status = (snapshot.get("refund_status") or "PENDING").upper()
        new_arn = snapshot.get("refund_arn") or ""

        # Preserve initial note/refund_id if missing in incoming payload
        if prev and not snapshot.get("refund_note") and prev.get("refund_note"):
            snapshot["refund_note"] = prev.get("refund_note")
        if prev and not snapshot.get("refund_id") and prev.get("refund_id"):
            snapshot["refund_id"] = prev.get("refund_id")

        new_meta = {**meta, "refund": snapshot}
        payment.metadata_info = new_meta
        await self.db.execute(
            text(
                "UPDATE payments SET metadata_info = CAST(:meta AS jsonb), updated_at = now() WHERE id = :pid"
            ),
            {"meta": json.dumps(new_meta), "pid": str(payment.id)},
        )

        # Keep payment.status = REFUNDED when refund exists
        if payment.status == PaymentStatus.SUCCESS and new_status in ("PENDING", "ONHOLD", "SUCCESS"):
            await self.repository.update_status(payment.id, PaymentStatus.REFUNDED)

        changed = (not prev) or (prev_status != new_status) or (new_arn and new_arn != prev_arn)
        if changed:
            await self.repository.log_event(
                payment.id,
                "refund_status_updated",
                {
                    "source": source,
                    "refund_id": snapshot.get("refund_id"),
                    "cf_refund_id": snapshot.get("cf_refund_id"),
                    "refund_status": new_status,
                    "status_description": snapshot.get("status_description"),
                    "refund_arn": snapshot.get("refund_arn"),
                    "refund_amount": snapshot.get("refund_amount"),
                    "estimated_by": snapshot.get("estimated_by"),
                    "processed_at": snapshot.get("processed_at"),
                },
            )

        order = await self.order_repository.get_by_id(payment.order_id)
        if order and emit_notification:
            should_notify = (not prev and notify_on_initial) or (
                bool(prev) and (prev_status != new_status or (new_arn and new_arn != prev_arn))
            )
            if should_notify:
                rid = str(snapshot.get("refund_id") or "")
                already_sent = (await self.db.execute(
                    text("""
                        SELECT 1 FROM outbox_events
                        WHERE type IN ('order.refund_status', 'order.refunded')
                          AND payload->>'order_id' = :oid
                          AND upper(COALESCE(payload->>'refund_status', '')) = :rst
                          AND (:rid = '' OR payload->>'refund_id' = :rid)
                        LIMIT 1
                    """),
                    {"oid": str(order.id), "rst": new_status, "rid": rid},
                )).first()
                if not already_sent:
                    self.db.add(OutboxEvent(
                        tenant_id=order.business_id,
                        type="order.refund_status",
                        payload={
                            "order_id": str(order.id),
                            "order_number": order.order_number,
                            "user_id": str(order.user_id),
                            "refund_amount": int(snapshot.get("refund_amount") or payment.amount),
                            "refund_id": snapshot.get("refund_id"),
                            "cf_refund_id": snapshot.get("cf_refund_id"),
                            "refund_status": new_status,
                            "status_description": snapshot.get("status_description"),
                            "refund_arn": snapshot.get("refund_arn"),
                            "refund_mode": snapshot.get("refund_mode"),
                            "refund_speed": snapshot.get("refund_speed"),
                            "reason": snapshot.get("refund_note"),
                            "created_at": snapshot.get("created_at"),
                            "processed_at": snapshot.get("processed_at"),
                            "estimated_by": snapshot.get("estimated_by"),
                            "provider": snapshot.get("provider") or "cashfree",
                        },
                    ))

        await self.db.commit()
        return snapshot

    async def sync_payment_refund_status(
        self,
        payment_id: str,
        *,
        emit_notification: bool = True,
        notify_on_initial: bool = True,
        throttled: bool = False,
    ) -> Optional[dict[str, Any]]:
        """Poll Cashfree GET /orders/{id}/refunds and update local refund tracking."""
        payment = await self.repository.get_by_id(payment_id)
        if not payment or not payment.provider or payment.provider.value.lower() != "cashfree":
            return (payment.metadata_info or {}).get("refund") if payment else None

        meta = dict(payment.metadata_info or {})
        existing = meta.get("refund") if isinstance(meta.get("refund"), dict) else None
        if throttled and existing and (existing.get("refund_status") or "").upper() in ("SUCCESS", "FAILED", "CANCELLED"):
            return existing

        if throttled:
            try:
                from core.redis import redis_manager
                if redis_manager.client:
                    acquired = await redis_manager.client.set(
                        f"refund:sync:{payment.id}", "1", nx=True, ex=120
                    )
                    if not acquired and existing:
                        return existing
            except Exception:
                pass

        cf_order_id = payment.provider_order_id or f"cf_{str(payment.order_id).replace('-', '_')}"
        provider = get_provider("cashfree")
        refunds = await provider.fetch_refunds(cf_order_id)
        if not refunds:
            return existing

        # Prefer matching stored refund_id / event refund_id, else latest entry
        target_rid = (existing or {}).get("refund_id")
        if not target_rid:
            ev_rid = (await self.db.execute(
                text(
                    "SELECT payload->>'provider_refund_id' FROM payment_events "
                    "WHERE payment_id = :pid AND event_type = 'payment_refunded' "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"pid": str(payment.id)},
            )).scalar()
            target_rid = ev_rid

        chosen = None
        if target_rid:
            chosen = next((r for r in refunds if str(r.get("refund_id")) == str(target_rid)), None)
        if chosen is None:
            refunds_sorted = sorted(refunds, key=lambda r: str(r.get("created_at") or ""), reverse=True)
            chosen = refunds_sorted[0]

        snapshot = _normalize_refund_snapshot(
            chosen,
            provider_name="cashfree",
            fallback_amount_paise=payment.amount,
            fallback_refund_id=target_rid,
        )
        return await self._apply_refund_snapshot(
            payment,
            snapshot,
            source="cashfree_refunds_api",
            emit_notification=emit_notification,
            notify_on_initial=notify_on_initial,
        )

    async def sync_order_refund_status(
        self,
        order_id: str,
        *,
        throttled: bool = True,
        emit_notification: bool = True,
    ) -> Optional[dict[str, Any]]:
        """Find the latest refunded/captured Cashfree payment for an order and sync refund state."""
        res = await self.db.execute(
            text(
                "SELECT id FROM payments "
                "WHERE order_id = :oid AND provider = 'CASHFREE' AND status IN ('REFUNDED', 'SUCCESS') "
                "ORDER BY CASE WHEN status = 'REFUNDED' THEN 0 ELSE 1 END, created_at DESC LIMIT 1"
            ),
            {"oid": str(order_id)},
        )
        pid = res.scalar()
        if not pid:
            return None
        return await self.sync_payment_refund_status(
            str(pid),
            emit_notification=emit_notification,
            notify_on_initial=True,
            throttled=throttled,
        )

    async def _webhook_refund_status(self, entity: dict) -> dict:
        refund_entity = entity.get("refund") or {}
        if not refund_entity:
            return {"ignored": True}
        payment = await self._find_payment_by_entity(entity)
        if not payment:
            provider_order_id = refund_entity.get("order_id")
            cf_payment_id = str(refund_entity.get("cf_payment_id") or "")
            if cf_payment_id:
                row = (await self.db.execute(
                    text("SELECT id FROM payments WHERE provider_payment_id = :ppid LIMIT 1"),
                    {"ppid": cf_payment_id},
                )).first()
                if row:
                    payment = await self.repository.get_by_id(row[0])
            if not payment and provider_order_id:
                row = (await self.db.execute(
                    text("SELECT id FROM payments WHERE provider_order_id = :poid ORDER BY created_at DESC LIMIT 1"),
                    {"poid": str(provider_order_id)},
                )).first()
                if row:
                    payment = await self.repository.get_by_id(row[0])
        if not payment:
            return {"payment_not_found": True}

        snapshot = _normalize_refund_snapshot(
            refund_entity,
            provider_name="cashfree",
            fallback_amount_paise=payment.amount,
        )
        await self._apply_refund_snapshot(
            payment,
            snapshot,
            source="cashfree_refund_webhook",
            emit_notification=True,
            notify_on_initial=True,
        )
        return {"refund_synced": snapshot.get("refund_status")}

    # ------------------------------------------------------------------ #
    # Webhook (source of truth)                                           #
    # ------------------------------------------------------------------ #

    async def handle_webhook(
        self,
        signature: str,
        raw_payload: bytes,
        timestamp: str,
        event_id: Optional[str] = None,
    ) -> dict:
        payload_str = raw_payload.decode("utf-8", errors="replace")
        payload_to_verify = timestamp + payload_str

        # Cashfree signs webhooks with your PG Client Secret (or a dedicated
        # CASHFREE_WEBHOOK_SECRET if separately configured). Accept either
        # configured non-empty secret so a missing/stale webhook_secret override
        # never drops genuine Cashfree notifications.
        provider = get_provider("cashfree")
        candidate_secrets = [
            s for s in (
                settings.cashfree_webhook_secret.get_secret_value(),
                settings.cashfree_client_secret.get_secret_value(),
            )
            if s
        ]
        if not candidate_secrets:
            logger.error("Cashfree webhook rejected: neither CASHFREE_WEBHOOK_SECRET nor CASHFREE_CLIENT_SECRET is set")
            raise DomainException("Payment provider not configured", code="PAYMENT_FAILED")

        is_valid = False
        for secret in candidate_secrets:
            if await provider.verify_signature(payload_to_verify, signature, secret):
                is_valid = True
                break
        if not is_valid:
            logger.warning(
                "Cashfree webhook: invalid signature (ts=%s sig_prefix=%s)",
                timestamp, (signature or "")[:8],
            )
            raise DomainException("Invalid webhook signature", code="BAD_REQUEST", status_code=400)

        payload = json.loads(payload_str)
        event_name = payload.get("type", "")
        entity = payload.get("data", {})

        # Idempotency check BEFORE executing side effects; commit the dedup marker
        # AFTER processing succeeds so a transient race (e.g. payment_not_found)
        # never permanently poisons Cashfree retries for 7 days.
        import hashlib
        pay_entity = entity.get("payment") or {}
        refund_entity = entity.get("refund") or {}
        payment_id = str(pay_entity.get("cf_payment_id") or "")
        if refund_entity:
            r_id = str(refund_entity.get("refund_id") or refund_entity.get("cf_refund_id") or "")
            r_status = str(refund_entity.get("refund_status") or "").upper()
            dedup_id = f"{event_name}_{r_id}_{r_status}" if r_id else hashlib.sha256(raw_payload).hexdigest()
        else:
            dedup_id = f"{event_name}_{payment_id}" if payment_id else hashlib.sha256(raw_payload).hexdigest()

        from core.redis import redis_manager
        dedup_key = f"webhook:seen:{dedup_id}"
        if await redis_manager.client.get(dedup_key):
            return {"status": "duplicate_ignored", "event": event_name}

        handled = None
        should_mark_seen = True
        try:
            if event_name == "PAYMENT_SUCCESS_WEBHOOK":
                handled = await self._webhook_payment_captured(entity)
            elif event_name == "PAYMENT_FAILED_WEBHOOK":
                handled = await self._webhook_payment_failed(entity)
            elif event_name == "PAYMENT_USER_DROPPED_WEBHOOK":
                handled = await self._webhook_payment_user_dropped(entity)
            elif event_name in ("REFUND_STATUS_WEBHOOK", "REFUND_PROCESSED_WEBHOOK"):
                handled = await self._webhook_refund_status(entity)
            else:
                handled = {"ignored": True}

            if isinstance(handled, dict) and handled.get("payment_not_found"):
                should_mark_seen = False
                order_eid = ((entity.get("order") or {}).get("order_id")) or "?"
                logger.warning(
                    "Cashfree webhook %s: payment_not_found order_id=%s cf_payment_id=%s",
                    event_name, order_eid, payment_id or "?",
                )
        except DomainException as exc:
            # Log but 200 — payment provider retries on non-2xx and we may just not
            # have the payment locally yet (race with initiate).
            should_mark_seen = False
            logger.warning("webhook %s handling issue: %s", event_name, exc.message)

        if should_mark_seen:
            await redis_manager.client.set(dedup_key, event_name, nx=True, ex=7 * 24 * 3600)

        return {"status": "success", "event": event_name, "handled": handled}

    async def _find_payment_by_entity(self, entity: dict) -> Optional[Payment]:
        pay_entity = entity.get("payment") or {}
        order_entity = entity.get("order") or {}
        provider_order_id = order_entity.get("order_id")
        provider_payment_id = str(pay_entity.get("cf_payment_id")) if pay_entity.get("cf_payment_id") else None

        if provider_payment_id:
            res = await self.db.execute(
                text("SELECT * FROM payments WHERE provider_payment_id = :ppid LIMIT 1"),
                {"ppid": provider_payment_id},
            )
            row = res.mappings().first()
            if row:
                return await self.repository.get_by_id(row["id"])
        if provider_order_id:
            res = await self.db.execute(
                text("SELECT * FROM payments WHERE provider_order_id = :poid ORDER BY created_at DESC LIMIT 1"),
                {"poid": provider_order_id},
            )
            row = res.mappings().first()
            if row:
                return await self.repository.get_by_id(row["id"])
            # Fallback: Cashfree sets order_id = "cf_<uuid_with_underscores>" and also
            # echoes order_tags.order_id.
            local_order_id = (order_entity.get("order_tags") or {}).get("order_id")
            if not local_order_id and isinstance(provider_order_id, str) and provider_order_id.startswith("cf_"):
                local_order_id = provider_order_id[3:].replace("_", "-")
            if local_order_id:
                res = await self.db.execute(
                    text(
                        "SELECT * FROM payments WHERE order_id = :oid AND provider = 'CASHFREE' "
                        "ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"oid": str(local_order_id)},
                )
                row = res.mappings().first()
                if row:
                    return await self.repository.get_by_id(row["id"])
        return None

    async def _webhook_payment_captured(self, entity: dict) -> dict:
        payment = await self._find_payment_by_entity(entity)
        if not payment:
            return {"payment_not_found": True}
        pay_entity = entity.get("payment") or {}

        # Amount integrity from the provider itself (Decimal avoids float truncation)
        provider_amount = pay_entity.get("payment_amount")
        settled_paise = _amount_str_to_paise(provider_amount)
        if settled_paise is not None and settled_paise != payment.amount:
            await self.repository.log_event(
                payment.id, "webhook_amount_mismatch",
                {"provider_amount": provider_amount, "settled_paise": settled_paise, "local_amount": payment.amount},
            )
            await self.db.commit()
            logger.error("webhook amount mismatch payment=%s expected=%s got=%s", payment.id, payment.amount, settled_paise)
            return {"amount_mismatch": True}

        cf_pid = str(pay_entity.get("cf_payment_id") or payment.provider_order_id or "")
        await self._capture(payment, cf_pid, source="webhook", allow_restore_expired=True)
        return {"captured": True}

    async def _webhook_payment_user_dropped(self, entity: dict) -> dict:
        payment = await self._find_payment_by_entity(entity)
        if not payment:
            return {"payment_not_found": True}
        pay_entity = entity.get("payment") or {}
        await self.repository.log_event(
            payment.id,
            "payment_user_dropped",
            {
                "cf_payment_id": str(pay_entity.get("cf_payment_id") or ""),
                "payment_message": pay_entity.get("payment_message") or "user_dropped",
            },
        )
        await self.db.commit()
        return {"user_dropped_logged": True}

    async def _webhook_payment_failed(self, entity: dict) -> dict:
        payment = await self._find_payment_by_entity(entity)
        if not payment:
            return {"payment_not_found": True}
        pay_entity = entity.get("payment") or {}
        reason = pay_entity.get("payment_message") or "payment.failed"
        await self._fail(payment, reason, str(pay_entity.get("cf_payment_id", "")))
        return {"failed": True}

    # ------------------------------------------------------------------ #
    # EaseBuzz callback / webhook handler                                 #
    # ------------------------------------------------------------------ #

    async def handle_easebuzz_callback(
        self,
        txnid: str,
        status: str,
        callback_data: dict,
    ) -> dict:
        """Process an EaseBuzz surl/furl callback or background webhook.

        Security:
          - Hash MUST be verified BEFORE calling this method (done in the router).
          - We look up the payment by txnid from our own DB (not trusting client order_id).
          - We cross-verify with EaseBuzz status API before marking PAID.
          - Operation is idempotent — duplicate calls are no-ops.
        """
        import hashlib as _hashlib
        from core.redis import redis_manager

        if not txnid:
            logger.warning("EaseBuzz callback missing txnid")
            return {"error": "missing_txnid"}

        # Dedup: same txnid + status combination. TTL is deliberately short —
        # the payment-level idempotency below is the real guard, and a short
        # TTL stops a forged callback from poisoning the key and blocking the
        # genuine Easebuzz retry.
        dedup_key = f"eb:cb:seen:{txnid}:{status}"
        first_time = await redis_manager.client.set(
            dedup_key, "1", nx=True, ex=3600
        )
        if not first_time:
            logger.info("EaseBuzz: duplicate callback for txnid=%s ignored", txnid)
            return {"status": "duplicate_ignored"}

        # Find payment by txnid stored in metadata
        res = await self.db.execute(
            text(
                "SELECT id FROM payments WHERE metadata_info->>'txnid' = :txnid "
                "ORDER BY created_at DESC LIMIT 1"
            ),
            {"txnid": txnid},
        )
        row = res.first()
        if not row:
            logger.warning("EaseBuzz: payment not found for txnid=%s", txnid)
            return {"payment_not_found": True}

        payment = await self.repository.get_by_id(row[0])
        if not payment:
            return {"payment_not_found": True}

        order = await self.order_repository.get_by_id(payment.order_id)

        # Idempotency: already captured
        if payment.status == PaymentStatus.SUCCESS:
            logger.info("EaseBuzz: txnid=%s already captured — no-op", txnid)
            return {"already_captured": True}

        if payment.status in (PaymentStatus.CANCELLED, PaymentStatus.REFUNDED):
            logger.warning(
                "EaseBuzz: txnid=%s status=%s — ignoring callback for terminal state",
                txnid,
                payment.status,
            )
            return {"terminal_state": payment.status.value}

        amount_str = callback_data.get("amount", "")
        # Fast-fail: if the callback itself claims an amount that differs from
        # the stored payment, reject before any state change. (The decisive
        # check is the settled amount from the status API below.)
        if amount_str:
            try:
                callback_amount_paise = round(float(amount_str) * 100)
                if callback_amount_paise != payment.amount:
                    logger.error(
                        "EaseBuzz: AMOUNT MISMATCH txnid=%s expected=%s got=%s — rejecting",
                        txnid,
                        payment.amount,
                        callback_amount_paise,
                    )
                    await self.repository.log_event(
                        payment.id, "easebuzz_amount_mismatch",
                        {"callback_amount": amount_str, "stored_amount_paise": payment.amount},
                    )
                    await self.db.commit()
                    return {"amount_mismatch": True}
            except (ValueError, TypeError):
                pass

        # Cross-verify with EaseBuzz status API — the ONLY source of truth for
        # capture. The callback hash is treated as routing metadata only: the
        # salt must be assumed known, so a valid hash never proves payment.
        try:
            fetched = await get_provider("easebuzz").fetch_payment(txnid)
            provider_status = str(fetched.get("status", "")).upper()
            logger.info("EaseBuzz status API: txnid=%s status=%s", txnid, provider_status)
        except Exception as exc:
            logger.error("EaseBuzz: status API fetch failed for txnid=%s: %s", txnid, exc)
            # Never fall back to the callback's own claim — park for review.
            await self.repository.log_event(
                payment.id, "easebuzz_status_api_error",
                {"txnid": txnid, "error": str(exc), "callback_status": status},
            )
            await self.db.commit()
            return {"pending_verification": True}

        if provider_status == "SUCCESS":
            settled = fetched.get("raw", {}) or {}
            settled_paise = _amount_str_to_paise(settled.get("amount"))
            if settled_paise is not None and settled_paise != payment.amount:
                logger.error(
                    "EaseBuzz: SETTLED AMOUNT MISMATCH txnid=%s expected=%s got=%s — rejecting",
                    txnid, payment.amount, settled_paise,
                )
                await self.repository.log_event(
                    payment.id, "easebuzz_settled_amount_mismatch",
                    {"settled_paise": settled_paise, "expected_paise": payment.amount},
                )
                await self.db.commit()
                return {"amount_mismatch": True}
            provider_payment_id = settled.get("easepayid") or txnid
            await self._capture(payment, provider_payment_id, source="easebuzz_status_api")
            return {"captured": True, "order_number": order.order_number if order else None}

        if provider_status in ("FAILED", "FAILURE", "BOUNCED"):
            reason = callback_data.get("error_Message") or callback_data.get("field9") or "payment_failed"
            provider_payment_id = callback_data.get("easepayid") or txnid
            await self._fail(payment, reason, provider_payment_id)
            return {"failed": True, "order_number": order.order_number if order else None}

        if provider_status == "USERCANCEL":
            await self._fail(payment, "user_cancelled", txnid)
            return {"cancelled": True}

        # Pending / unknown / unverifiable → no state change. A genuine later
        # callback or the reconciliation job will resolve it.
        logger.info("EaseBuzz: unresolved status=%s (api=%s) txnid=%s — parked", status, provider_status, txnid)
        await self.repository.log_event(
            payment.id, "easebuzz_unresolved_status",
            {"status": status, "provider_status": provider_status, "txnid": txnid},
        )
        await self.db.commit()
        return {"pending": provider_status or "unknown"}

