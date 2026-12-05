"""WhatsApp order updates via MSG91 (optional, env-gated).

Off by default: get_whatsapp_provider() returns None unless
WHATSAPP_ENABLED=true AND MSG91 auth + at least one approved WABA template
name are configured (template names are per-business WABA approvals the
owner must create in Meta/MSG91 — code cannot invent them). When a template
for an event is missing, that notification is skipped silently; nothing
blocks the order flow.
"""
import logging
from typing import Any, Dict, Optional

import httpx

from core.config import settings

logger = logging.getLogger(__name__)

# Events we can notify about — maps to WABA template names from settings.
SUPPORTED_EVENTS = (
    "order.shipped",
    "order.delivered",
    "order.created",
    "order.confirmed",
    "order.cancelled",
    "order.out_for_delivery",
    "order.refunded",
    "payment.captured",
    "payment.failed",
    "product.back_in_stock",
    "stock_alert.subscribed",
)


def format_inr(paise: int | float | None) -> str:
    """Format paise into Indian Rupee currency string (₹1,19,900 grouping —
    the same en-IN format the storefront and emails use)."""
    from core.money import format_inr_paise
    return format_inr_paise(paise)


def build_template_components(event_type: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """Map dynamic template variables into MSG91's to_and_components schema."""
    customer_name = str(values.get("customer_name") or "Valued Customer")
    order_number = str(values.get("order_number") or "")
    tracking_number = str(values.get("tracking_number") or "")
    amount_str = str(values.get("amount_formatted") or "")
    ref_id = str(values.get("reference_id") or "")

    components: Dict[str, Any] = {}

    if event_type == "order.shipped":
        # {{1}} = Customer Name, {{2}} = Order Number, {{3}} = Tracking AWB
        components["body_1"] = {"type": "text", "value": customer_name}
        components["body_2"] = {"type": "text", "value": order_number}
        components["body_3"] = {"type": "text", "value": tracking_number}
        if order_number:
            components["button_1"] = {"subtype": "url", "type": "text", "value": order_number}

    elif event_type in ("order.delivered", "order.created", "order.confirmed", "order.cancelled"):
        # {{1}} = Customer Name, {{2}} = Order Number
        components["body_1"] = {"type": "text", "value": customer_name}
        components["body_2"] = {"type": "text", "value": order_number}
        if order_number:
            components["button_1"] = {"subtype": "url", "type": "text", "value": order_number}

    elif event_type == "order.out_for_delivery":
        # {{1}} = Customer Name, {{2}} = Order Number, {{3}} = Tracking AWB
        components["body_1"] = {"type": "text", "value": customer_name}
        components["body_2"] = {"type": "text", "value": order_number}
        components["body_3"] = {"type": "text", "value": tracking_number}
        if order_number:
            components["button_1"] = {"subtype": "url", "type": "text", "value": order_number}

    elif event_type in ("payment.captured", "payment.success"):
        # {{1}} = Customer Name, {{2}} = Amount, {{3}} = Order Number, {{4}} = Txn Ref ID
        components["body_1"] = {"type": "text", "value": customer_name}
        components["body_2"] = {"type": "text", "value": amount_str}
        components["body_3"] = {"type": "text", "value": order_number}
        components["body_4"] = {"type": "text", "value": ref_id or "Completed"}
        if order_number:
            components["button_1"] = {"subtype": "url", "type": "text", "value": order_number}

    elif event_type == "payment.failed":
        # {{1}} = Customer Name, {{2}} = Order Number, {{3}} = Amount
        components["body_1"] = {"type": "text", "value": customer_name}
        components["body_2"] = {"type": "text", "value": order_number}
        components["body_3"] = {"type": "text", "value": amount_str}
        if order_number:
            components["button_1"] = {"subtype": "url", "type": "text", "value": order_number}

    elif event_type == "order.refunded":
        # {{1}} = Customer Name, {{2}} = Refund Amount, {{3}} = Order Number, {{4}} = Refund Ref
        components["body_1"] = {"type": "text", "value": customer_name}
        components["body_2"] = {"type": "text", "value": amount_str}
        components["body_3"] = {"type": "text", "value": order_number}
        components["body_4"] = {"type": "text", "value": ref_id or "Processed"}
        if order_number:
            components["button_1"] = {"subtype": "url", "type": "text", "value": order_number}

    elif event_type == "product.back_in_stock":
        # {{1}} = Customer Name, {{2}} = Product Name, Button 1 {{1}} = Product Slug
        prod_name = str(values.get("product_name") or "Your item")
        slug = str(values.get("slug") or "")
        components["body_1"] = {"type": "text", "value": customer_name}
        components["body_2"] = {"type": "text", "value": prod_name}
        if slug:
            components["button_1"] = {"subtype": "url", "type": "text", "value": slug}

    elif event_type == "stock_alert.subscribed":
        # {{1}} = Customer Name, {{2}} = Product Name
        prod_name = str(values.get("product_name") or "Your item")
        components["body_1"] = {"type": "text", "value": customer_name}
        components["body_2"] = {"type": "text", "value": prod_name}

    else:
        components["body_1"] = {"type": "text", "value": customer_name}
        components["body_2"] = {"type": "text", "value": order_number}
        if order_number:
            components["button_1"] = {"subtype": "url", "type": "text", "value": order_number}

    return components


class Msg91WhatsAppProvider:
    """MSG91 WhatsApp outbound (template messages and 24h session free-form messages)."""

    API_URL = "https://control.msg91.com/api/v5/whatsapp/whatsapp-outbound-message/bulk/"
    SESSION_API_URL = "https://control.msg91.com/api/v5/whatsapp/whatsapp-outbound-message/"
    TEMPLATE_LIST_URL = "https://control.msg91.com/api/v5/whatsapp/get-template-client"
    _TEMPLATE_CACHE_TTL = 600.0
    _approved_cache: Dict[str, tuple[float, set[str]]] = {}

    def __init__(self, auth_key: str, from_number: str, templates: Dict[str, str]):
        self._auth_key = auth_key
        self._from = from_number
        self._templates = templates  # event_type -> approved template name

    async def _is_template_approved(self, client: httpx.AsyncClient, template_name: str) -> bool:
        """Verify template is approved in MSG91 for language 'en' (cached 10m) so
        pending/unapproved templates never trigger 132001 alert failures."""
        if settings.is_test:
            return True
        import time

        now = time.monotonic()
        cached = self._approved_cache.get(self._from)
        if cached and (now - cached[0]) < self._TEMPLATE_CACHE_TTL:
            return template_name in cached[1]
        try:
            resp = await client.get(
                f"{self.TEMPLATE_LIST_URL}/{self._from}",
                headers={"authkey": self._auth_key, "accept": "application/json"},
                timeout=8.0,
            )
            if resp.status_code != 200:
                return True  # don't block sends if metadata lookup is temporarily down
            data = resp.json()
            approved: set[str] = set()
            for item in (data.get("data") if isinstance(data, dict) else []) or []:
                name = str(item.get("name") or "").strip()
                langs = item.get("languages") or []
                if any(
                    str(l.get("language") or "").lower() == "en"
                    and str(l.get("status") or "").lower() == "approved"
                    for l in langs
                ):
                    approved.add(name)
            self._approved_cache[self._from] = (now, approved)
            return template_name in approved
        except Exception as exc:
            logger.debug("whatsapp template cache refresh skipped: %s", exc)
            return True

    async def send_session_message(self, to_phone: str, text_content: str) -> bool:
        """Send free-form text message during active 24-hour customer service window."""
        mobile = to_phone.lstrip("+").strip().replace(" ", "").replace("-", "")
        if len(mobile) == 10:
            mobile = f"91{mobile}"

        params = {
            "integrated_number": self._from,
            "recipient_number": mobile,
            "content_type": "text",
            "text": text_content,
        }
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    self.SESSION_API_URL,
                    params=params,
                    headers={
                        "authkey": self._auth_key,
                        "Content-Type": "application/json",
                        "accept": "application/json",
                    },
                )
            if resp.status_code >= 400:
                logger.error("whatsapp session send failed %s: %s", resp.status_code, resp.text[:200])
                return False
            return True
        except httpx.RequestError as exc:
            logger.error("whatsapp session send error: %s", exc)
            return False

    async def send_template(self, to_phone: str, event_type: str, values: Dict[str, Any]) -> bool:
        template_name = self._templates.get(event_type)
        if not template_name:
            return False
        mobile = to_phone.lstrip("+").strip().replace(" ", "").replace("-", "")
        if len(mobile) == 10:
            mobile = f"91{mobile}"

        components = build_template_components(event_type, values)

        payload = {
            "integrated_number": self._from,
            "content_type": "template",
            "payload": {
                "messaging_product": "whatsapp",
                "type": "template",
                "template": {
                    "name": template_name,
                    "language": {
                        "code": "en",
                        "policy": "deterministic",
                    },
                    "to_and_components": [
                        {
                            "to": [mobile],
                            "components": components,
                        }
                    ],
                },
            },
        }

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                if not await self._is_template_approved(client, template_name):
                    logger.warning(
                        "whatsapp skipped for %s: template '%s' is not approved in en on MSG91",
                        event_type,
                        template_name,
                    )
                    return False
                resp = await client.post(
                    self.API_URL,
                    json=payload,
                    headers={"authkey": self._auth_key, "Content-Type": "application/json"},
                    follow_redirects=True,
                )
            if resp.status_code >= 400:
                logger.error("whatsapp send failed %s: %s", resp.status_code, resp.text[:300])
                return False
            data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            status_val = str(data.get("status", "")).strip().lower()
            if data.get("hasError") is True or status_val in ("fail", "error", "failed"):
                if "132001" in resp.text:
                    self._approved_cache.pop(self._from, None)
                logger.error("whatsapp msg91 error: %s", resp.text[:300])
                return False
            logger.info("whatsapp msg91 sent successfully: request_id=%s", data.get("request_id"))
            return True
        except httpx.RequestError as exc:
            logger.error("whatsapp send error: %s", exc)
            return False


def get_whatsapp_provider() -> Optional[Msg91WhatsAppProvider]:
    """Returns the provider only when fully configured; None means 'off'."""
    if not settings.whatsapp_enabled:
        return None
    auth_key = settings.msg91_auth_key.get_secret_value() if settings.msg91_auth_key else ""
    templates = {}
    for pair in (settings.msg91_whatsapp_templates or "").split(","):
        if "=" in pair:
            event, name = pair.split("=", 1)
            event, name = event.strip(), name.strip()
            if event in SUPPORTED_EVENTS and name:
                templates[event] = name
    if not auth_key or not settings.msg91_whatsapp_from or not templates:
        logger.warning("WHATSAPP_ENABLED=true but MSG91 config incomplete — WhatsApp off")
        return None
    return Msg91WhatsAppProvider(auth_key, settings.msg91_whatsapp_from, templates)


async def maybe_send_order_whatsapp(session, event_type: str, payload: dict) -> Optional[bool]:
    """Dispatch hook for order.*, payment.*, and stock alerts outbox events.
    No-op when WhatsApp is off or the recipient has no phone on file."""
    if not (
        event_type.startswith("order.")
        or event_type.startswith("payment.")
        or event_type in ("product.back_in_stock", "stock_alert.subscribed")
    ):
        return None
    provider = get_whatsapp_provider()
    if provider is None:
        return None
    if event_type not in SUPPORTED_EVENTS:
        return None

    from sqlalchemy import text
    from modules.users.profile_sync import is_placeholder_name

    user_id = payload.get("user_id")
    order_id = payload.get("order_id")
    phone = payload.get("phone")
    raw_name = str(payload.get("first_name") or payload.get("customer_name") or "").strip()
    customer_name = "" if is_placeholder_name(raw_name) else raw_name

    # Stock alerts payload handling
    if event_type in ("product.back_in_stock", "stock_alert.subscribed"):
        if not customer_name and user_id:
            res = (await session.execute(
                text("SELECT first_name FROM users WHERE id = :uid"),
                {"uid": str(user_id)},
            )).first()
            if res and not is_placeholder_name(res[0]):
                customer_name = str(res[0]).strip()
        customer_name = customer_name or "Valued Customer"
        if not phone:
            return None
        return await provider.send_template(
            to_phone=phone,
            event_type=event_type,
            values={
                "customer_name": customer_name,
                "product_name": payload.get("product_name") or "Your item",
                "slug": payload.get("slug") or "",
            },
        )

    # Check inline shipping_address first when name or phone is missing/placeholder
    inline_sa = payload.get("shipping_address")
    if isinstance(inline_sa, dict):
        phone = phone or inline_sa.get("phone") or inline_sa.get("mobile")
        if not customer_name:
            cand = str(inline_sa.get("first_name") or inline_sa.get("full_name") or inline_sa.get("name") or "").strip()
            if cand and not is_placeholder_name(cand):
                customer_name = cand.split()[0]

    # 1. Lookup user phone & non-placeholder name if missing
    if user_id and (not phone or not customer_name):
        res = (await session.execute(
            text("SELECT phone, first_name, last_name FROM users WHERE id = :uid"),
            {"uid": str(user_id)},
        )).first()
        if res:
            phone = phone or res[0]
            if not customer_name and not is_placeholder_name(res[1], res[2]):
                customer_name = str(res[1] or res[2] or "").strip()

    # 2. Check order shipping_address if phone or real name is still missing
    if (not phone or not customer_name) and order_id:
        res = (await session.execute(
            text("SELECT shipping_address FROM orders WHERE id = :oid"),
            {"oid": str(order_id)},
        )).first()
        if res and isinstance(res[0], dict):
            addr = res[0]
            phone = phone or addr.get("phone") or addr.get("mobile")
            if not customer_name:
                cand = str(addr.get("first_name") or addr.get("full_name") or addr.get("name") or "").strip()
                if cand and not is_placeholder_name(cand):
                    customer_name = cand.split()[0]

    if not phone:
        return None

    customer_name = customer_name or "Valued Customer"
    order_number = payload.get("order_number") or ""
    tracking_number = payload.get("tracking_number") or ""
    if not tracking_number and event_type in ("order.shipped", "order.out_for_delivery"):
        tracking_number = order_number or "Dispatched"
    amount_paise = payload.get("amount") or payload.get("total")
    if (amount_paise is None or amount_paise == 0) and order_id:
        res = (await session.execute(
            text("SELECT total FROM orders WHERE id = :oid"),
            {"oid": str(order_id)},
        )).first()
        if res and res[0] is not None:
            amount_paise = res[0]
    amount_formatted = format_inr(amount_paise)
    ref_id = payload.get("provider_payment_id") or payload.get("payment_id") or payload.get("refund_reference") or ""

    return await provider.send_template(
        to_phone=phone,
        event_type=event_type,
        values={
            "customer_name": customer_name,
            "order_number": order_number,
            "tracking_number": tracking_number,
            "amount_formatted": amount_formatted,
            "reference_id": str(ref_id),
        },
    )
