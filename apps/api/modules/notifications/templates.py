"""ELEKTRIX transactional email templates.

Design system v2 (2026-09-29), benchmarked against Amazon / Apple / Shopify
transactional receipts (see docs/audit/ for the research notes):

- Single-column, 600px table-based layout, all styling inline (Gmail-safe).
- White header with the ELEKTRIX wordmark left (brand accent strip on top),
  order metadata right where applicable.
- Status pills (CONFIRMED / SHIPPED / DELIVERED / FAILED …) for instant state.
- One prominent ink CTA button per email.
- Itemised order table with right-aligned totals; COD/prepaid chip.
- Light legal footer with the full registered business identity.

Every function keeps the original signature (payload dict, storefront_url)
and returns (subject, html). The TEMPLATES map keys are the outbox contract —
never rename them without updating the worker.
"""

BRAND = "ELEKTRIX"
WORDMARK_URL = "https://elektrix.in/branding/wordmark.png"
SITE = "https://elektrix.in"

INK = "#0a0a0a"
MUTED = "#52525b"
FAINT = "#71717a"
LINE = "#e4e4e7"
PAPER = "#f4f4f5"
GREEN = "#059669"
RED = "#dc2626"
AMBER = "#b45309"

# Precomputed solid tints for status pills. 8-digit hex alpha (#05966914)
# renders fine in Gmail/Apple Mail but Outlook's Word engine drops the alpha
# channel (or the whole rule), so every pill colour ships its own light
# background + border instead of an alpha suffix.
PILL_TINTS = {
    GREEN: ("#ecfdf5", "#a7f3d0"),
    RED: ("#fef2f2", "#fecaca"),
    AMBER: ("#fffbeb", "#fde68a"),
}

LEGAL = (
    "M/S APANA ENTERPRISES &middot; DS1, 109, Near Indian Petrol Pump, "
    "Vijayipur, Gopalganj, Bihar 841508 &middot; GSTIN: 10COMPG4070G1ZB"
)


def _pill(text: str, color: str) -> str:
    bg, border = PILL_TINTS.get(color, (PAPER, LINE))
    return (
        f'<span style="display:inline-block;background:{bg};color:{color};'
        f'border:1px solid {border};border-radius:999px;padding:6px 14px;'
        f'font-size:11px;font-weight:700;letter-spacing:1.5px;">{text}</span>'
    )


def _meta_chip(text: str) -> str:
    return (
        f'<span style="display:inline-block;background:{INK};color:#ffffff;'
        f'border-radius:8px;padding:7px 14px;font-size:12px;font-weight:700;'
        f'letter-spacing:0.5px;">{text}</span>'
    )


def _cta(url: str, label: str) -> str:
    if not url:
        return ""
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" align="center" '
        f'style="margin:30px auto 4px;"><tr><td align="center" bgcolor="{INK}" '
        f'style="border-radius:12px;">'
        f'<a href="{url}" style="display:inline-block;background:{INK};color:#ffffff;'
        f'text-decoration:none;padding:15px 44px;border-radius:12px;font-weight:600;'
        f'font-size:15px;">{label}</a></td></tr></table>'
    )


def _shell(
    title: str,
    body_html: str,
    cta_url: str = "",
    cta_label: str = "",
    preheader: str = "",
    header_meta: str = "",
    pill: str = "",
) -> str:
    wordmark = (
        f'<a href="{SITE}" style="text-decoration:none;">'
        f'<img src="{WORDMARK_URL}" alt="ELEKTRIX" height="30" '
        f'style="display:block;border:0;" /></a>'
    )
    meta = f'<td align="right" valign="middle">{_meta_chip(header_meta)}</td>' if header_meta else ""
    pill_html = f'<div style="margin:0 0 16px;">{_pill(*pill)}</div>' if pill else ""
    pre = preheader or title
    return f"""<!DOCTYPE html>
<html lang="en" xmlns="http://www.w3.org/1999/xhtml"><head><meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<meta name="color-scheme" content="light" />
<meta name="x-apple-disable-message-reformatting" />
<title>{title}</title>
<style>
  /* Mobile: let the 600px card fill the screen instead of overflowing */
  @media only screen and (max-width:640px) {{
    .sm-container {{ width:100% !important; }}
    .sm-pad {{ padding-left:20px !important; padding-right:20px !important; }}
    .sm-h1 {{ font-size:21px !important; }}
    .sm-item {{ font-size:13px !important; }}
  }}
</style></head>
<body style="margin:0;padding:0;background:{PAPER};-webkit-text-size-adjust:100%;">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;">{pre}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{PAPER};">
<tr><td align="center" style="padding:28px 12px;">
  <table role="presentation" width="600" class="sm-container" cellpadding="0" cellspacing="0"
         style="max-width:600px;width:100%;background:#ffffff;border:1px solid {LINE};border-radius:14px;overflow:hidden;">
    <!-- Brand accent -->
    <tr><td style="height:4px;background:{GREEN};font-size:0;line-height:0;">&nbsp;</td></tr>
    <!-- Header -->
    <tr><td class="sm-pad" style="padding:20px 6% 18px;border-bottom:1px solid {LINE};">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
        <td align="left" valign="middle">{wordmark}</td>{meta}
      </tr></table>
    </td></tr>
    <!-- Body -->
    <tr><td class="sm-pad" style="padding:34px 7% 10px;font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
      {pill_html}
      <h1 class="sm-h1" style="margin:0 0 14px;font-size:23px;line-height:1.3;color:{INK};">{title}</h1>
      <div style="font-size:15px;line-height:1.65;color:{MUTED};">{body_html}</div>
      {_cta(cta_url, cta_label)}
    </td></tr>
    <!-- Help strip -->
    <tr><td class="sm-pad" style="padding:26px 7% 26px;font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
      <div style="background:{PAPER};border:1px solid {LINE};border-radius:12px;padding:14px 18px;text-align:center;">
        <span style="font-size:13px;color:{FAINT};">Need help?</span>&nbsp;&nbsp;
        <a href="{SITE}/order-tracking" style="color:{INK};font-size:13px;font-weight:600;text-decoration:none;">Track an order</a>
        &nbsp;<span style="color:{LINE};">|</span>&nbsp;
        <a href="{SITE}/support" style="color:{INK};font-size:13px;font-weight:600;text-decoration:none;">Support</a>
        &nbsp;<span style="color:{LINE};">|</span>&nbsp;
        <a href="{SITE}/faq" style="color:{INK};font-size:13px;font-weight:600;text-decoration:none;">FAQs</a>
      </div>
    </td></tr>
    <!-- Footer -->
    <tr><td style="background:#fafafa;border-top:1px solid {LINE};padding:22px 7%;text-align:center;
                  font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
      <p style="margin:0 0 8px;font-size:11px;line-height:1.7;color:{FAINT};">{LEGAL}</p>
      <p style="margin:0 0 8px;font-size:12px;color:{FAINT};">
        <a href="{SITE}" style="color:{MUTED};text-decoration:none;font-weight:600;">elektrix.in</a>
        &nbsp;&middot;&nbsp;
        <a href="mailto:support@elektrix.in" style="color:{MUTED};text-decoration:none;">support@elektrix.in</a>
        &nbsp;&middot;&nbsp;
        <a href="tel:+918092024066" style="color:{MUTED};text-decoration:none;">+91 80920 24066</a>
      </p>
      <p style="margin:0;font-size:10.5px;color:#a1a1aa;">
        You're receiving this email because you have an ELEKTRIX account.<br/>
        &copy; {BRAND} — all prices include GST where applicable.
      </p>
    </td></tr>
  </table>
</td></tr></table>
</body></html>"""


def _rupees(paise: float) -> str:
    """Indian-grouped rupees (₹1,19,900) — the storefront's en-IN format.

    Python's built-in `:,` renders western thousands (119,900), which every
    other ELEKTRIX surface shows differently."""
    from core.money import format_inr_paise
    return format_inr_paise(paise)


def _items_table(items: list) -> str:
    if not items:
        return ""
    rows = "".join(
        "<tr>"
        f"<td class='sm-item' style='padding:12px 4px;border-bottom:1px solid {LINE};color:{INK};font-size:14px;'>"
        f"{i.get('name','Item')}</td>"
        f"<td class='sm-item' style='padding:12px 4px;border-bottom:1px solid {LINE};text-align:center;"
        f"color:{MUTED};font-size:14px;'>{i.get('qty', 1)}</td>"
        f"<td class='sm-item' style='padding:12px 4px;border-bottom:1px solid {LINE};text-align:right;"
        f"color:{INK};font-size:14px;font-weight:600;'>"
        f"{_rupees(i.get('unit_price', 0) * i.get('qty', 1))}</td>"
        "</tr>"
        for i in items
    )
    subtotal = sum(i.get("unit_price", 0) * i.get("qty", 1) for i in items)
    return (
        f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
        f"style='margin:22px 0 8px;border:1px solid {LINE};border-radius:12px;border-collapse:separate;'>"
        "<tr style='background:#fafafa;'>"
        "<th style='padding:10px 4px;text-align:left;font-size:11px;color:#a1a1aa;"
        "letter-spacing:1.2px;text-transform:uppercase;'>Item</th>"
        "<th style='padding:10px 4px;text-align:center;font-size:11px;color:#a1a1aa;"
        "letter-spacing:1.2px;text-transform:uppercase;'>Qty</th>"
        "<th style='padding:10px 4px;text-align:right;font-size:11px;color:#a1a1aa;"
        "letter-spacing:1.2px;text-transform:uppercase;'>Amount</th>"
        f"</tr>{rows}"
        "<tr><td colspan='2' style='padding:12px 4px;text-align:right;color:#3f3f46;"
        f"font-size:13px;'>Subtotal</td>"
        f"<td style='padding:12px 4px;text-align:right;color:{INK};font-size:13px;'>{_rupees(subtotal)}</td></tr>"
        "</table>"
    )


def _pay_chip(payment_method: str, gateway: str = "") -> str:
    if not payment_method:
        return ""
    if payment_method == "COD":
        label = "Cash on Delivery"
    else:
        g = (gateway or "").strip()
        g = {"cashfree": "Cashfree", "easebuzz": "Easebuzz"}.get(g.lower())
        label = f"Paid online via {g}" if g else "Paid online"
    return (
        f'<div style="margin:16px 0 0;"><span style="display:inline-block;background:{PAPER};'
        f'border:1px solid {LINE};border-radius:8px;padding:6px 12px;font-size:12px;'
        f'color:{MUTED};">Payment: {label}</span></div>'
    )


def _payment_details(p: dict) -> str:
    """Payment details card: gateway, reference id, amount, status.

    Only rendered for prepaid orders — COD orders have no gateway.
    `amount` comes from the payment capture event; `total` is the fallback
    so the card never renders ₹0 when only the order payload is at hand."""
    amount = p.get("amount")
    if not amount:
        amount = p.get("total", 0)
    if not p.get("payment_gateway"):
        return ""
    g = p["payment_gateway"].strip()
    g_label = {"cashfree": "Cashfree", "easebuzz": "Easebuzz"}.get(g.lower(), g.title())
    ref = str(p.get("provider_payment_id") or "")
    ref_display = (ref[:18] + "…") if len(ref) > 18 else (ref or "—")
    rows = [
        ("Paid via", f"<b style='color:{INK};'>{g_label}</b>"),
        ("Payment reference", f"<span style='font-family:Menlo,Consolas,monospace;letter-spacing:0.4px;"
                              f"color:{INK};'>{ref_display}</span>"),
        ("Amount", f"<b style='color:{INK};'>{_rupees(amount)}</b>"),
        ("Status", f'<span style="color:{GREEN};font-weight:700;">Success</span>'),
    ]
    row_html = "".join(
        "<tr>"
        f"<td style='padding:8px 4px;color:{FAINT};font-size:13px;white-space:nowrap;'>"
        f"{k}</td>"
        f"<td style='padding:8px 4px;color:{MUTED};font-size:13px;text-align:right;'>"
        f"{v}</td>"
        "</tr>"
        for k, v in rows
    )
    return (
        f"<div style='margin:20px 0 0;'><table role='presentation' width='100%' cellpadding='0' "
        f"cellspacing='0' style='border:1px solid {LINE};border-radius:12px;'>"
        f"<tr><td style='background:#fafafa;padding:9px 14px;font-size:11px;font-weight:700;"
        f"letter-spacing:1.2px;text-transform:uppercase;color:#a1a1aa;border-radius:12px 12px 0 0;'>"
        f"Payment details</td></tr>"
        f"<tr><td style='padding:4px 14px;'>"
        f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0'>{row_html}</table>"
        f"</td></tr></table></div>"
    )


def _order_link(storefront_url: str) -> str:
    return f"{storefront_url}/account/orders"


def payment_failed(p: dict, storefront_url: str) -> tuple[str, str]:
    body = (
        f"We couldn't collect the payment for order <b style='color:{INK};'>"
        f"{p.get('order_number','')}</b> ({p.get('reason', 'payment declined')}). "
        "<b style='color:#3f3f46;'>No money was charged</b> — your items stay reserved, "
        "and you can safely retry from My Orders within 2 hours."
    )
    return (
        f"Action needed: payment for order {p.get('order_number','')} didn't go through",
        _shell("Payment didn't go through", body, _order_link(storefront_url), "Retry payment",
               preheader=f"{p.get('order_number','')} — no charge was made. Retry within 2 hours.",
               header_meta=f"ORDER {p.get('order_number','')}",
               pill=("PAYMENT FAILED", RED)),
    )


def order_created(p: dict, storefront_url: str) -> tuple[str, str]:
    name = p.get("first_name") or "there"
    items = p.get("items", [])
    gateway = p.get("payment_gateway", "")
    body = (
        f"Hi {name}, thank you for shopping with ELEKTRIX. Your order is confirmed and "
        "our team is preparing it for dispatch — you'll receive an update at every step."
        f"{_items_table(items)}"
        f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='margin:6px 0 0;'>"
        f"<tr><td style='text-align:right;color:{MUTED};font-size:14px;padding:4px 4px;'>Total</td>"
        f"<td style='text-align:right;color:{INK};font-size:18px;font-weight:700;padding:4px 4px;'>"
        f"{_rupees(p.get('total', 0))}</td></tr></table>"
        f"{_pay_chip(p.get('payment_method', ''), gateway)}"
        f"{_payment_details(p) if p.get('payment_method') == 'ONLINE' and gateway else ''}"
    )
    subject = f"Order confirmed: {p.get('order_number','')} — thanks, {name}!"
    return subject, _shell(
        "Your order is confirmed", body, f"{storefront_url}/order-tracking", "Track your order",
        preheader=f"Order {p.get('order_number','')} for {_rupees(p.get('total', 0))} is confirmed.",
        header_meta=f"ORDER {p.get('order_number','')}",
        pill=("ORDER CONFIRMED", GREEN),
    )


def payment_captured(p: dict, storefront_url: str) -> tuple[str, str]:
    body = (
        f"We've received your payment of <b style='color:{INK};'>{_rupees(p.get('amount', 0))}</b> "
        f"for order <b style='color:{INK};'>{p.get('order_number','')}</b>. "
        "Your order is now being prepared and will ship soon."
        f"{_payment_details(p)}"
    )
    subject = f"Payment received — order {p.get('order_number','')} is being prepared"
    return subject, _shell(
        "Payment successful", body, _order_link(storefront_url), "View order",
        preheader=f"We received {_rupees(p.get('amount', 0))} for {p.get('order_number','')}.",
        header_meta=f"ORDER {p.get('order_number','')}",
        pill=("PAYMENT RECEIVED", GREEN),
    )


def order_shipped(p: dict, storefront_url: str) -> tuple[str, str]:
    tracking = (
        f"<div style='margin:18px 0 0;background:{PAPER};border:1px solid {LINE};"
        f"border-radius:12px;padding:14px 18px;font-size:14px;color:{MUTED};'>"
        f"Tracking number: <b style='color:{INK};letter-spacing:0.5px;'>"
        f"{p.get('tracking_number','')}</b></div>"
        if p.get("tracking_number") else ""
    )
    link = p.get("tracking_url") or _order_link(storefront_url)
    body = (
        f"Good news — order <b style='color:{INK};'>{p.get('order_number','')}</b> has been "
        "dispatched and is on its way to you via Delhivery express." + tracking
    )
    return (
        f"Your order has shipped · {p.get('order_number','')}",
        _shell("Your order is on its way", body, link, "Track shipment",
               preheader=f"Order {p.get('order_number','')} has shipped.",
               header_meta=f"ORDER {p.get('order_number','')}",
               pill=("SHIPPED", AMBER)),
    )


def order_out_for_delivery(p: dict, storefront_url: str) -> tuple[str, str]:
    otp = str(p.get("delivery_otp") or "").strip()
    otp_block = ""
    if otp:
        otp_block = (
            f"<div style='margin:18px 0 0;background:{PAPER};border:1px solid {LINE};"
            f"border-radius:12px;padding:16px 18px;text-align:center;'>"
            f"<div style='font-size:12px;letter-spacing:1px;color:{MUTED};'>"
            "OPEN-BOX DELIVERY OTP</div>"
            f"<div style='font-size:30px;font-weight:700;letter-spacing:6px;color:{INK};"
            f"margin-top:8px;'>{otp}</div></div>"
        )
    body = (
        f"Order <b style='color:{INK};'>{p.get('order_number','')}</b> is out for delivery today. "
        "ELEKTRIX ships with mandatory open-box delivery: open and inspect the device in front of "
        "the delivery executive <b style='color:{INK};'>before</b> sharing the OTP below." + otp_block
    )
    return (
        f"Out for delivery · {p.get('order_number','')}",
        _shell("Your order arrives today", body, _order_link(storefront_url), "View order",
               preheader=f"Delivery OTP for {p.get('order_number','')}.",
               header_meta=f"ORDER {p.get('order_number','')}",
               pill=("OUT FOR DELIVERY", AMBER)),
    )


def order_delivered(p: dict, storefront_url: str) -> tuple[str, str]:
    body = (
        f"Order <b style='color:{INK};'>{p.get('order_number','')}</b> has been delivered — "
        "we hope you love it. If anything isn't right, our support team is one tap away "
        "and the 7-day easy-return window starts today."
    )
    return (
        f"Delivered · {p.get('order_number','')}",
        _shell("Delivered. Enjoy!", body, f"{storefront_url}/shop", "Shop again",
               preheader=f"Order {p.get('order_number','')} was delivered.",
               header_meta=f"ORDER {p.get('order_number','')}",
               pill=("DELIVERED", GREEN)),
    )


def order_cancelled(p: dict, storefront_url: str) -> tuple[str, str]:
    body = (
        f"Order <b style='color:{INK};'>{p.get('order_number','')}</b> has been cancelled. "
        "Any reserved stock has been released. If you paid online, your refund will be "
        "processed to the original payment method — no action is needed from you."
    )
    return (
        f"Order cancelled · {p.get('order_number','')}",
        _shell("Order cancelled", body, storefront_url, "Continue shopping",
               preheader=f"Order {p.get('order_number','')} was cancelled.",
               header_meta=f"ORDER {p.get('order_number','')}",
               pill=("CANCELLED", RED)),
    )


def _format_refund_date(val: object) -> str:
    if not val:
        return ""
    s = str(val).strip()
    if not s:
        return ""
    from datetime import datetime
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if len(s) <= 10:
            return dt.strftime("%d %b %Y").lstrip("0")
        return dt.strftime("%d %b %Y, %I:%M %p").lstrip("0")
    except ValueError:
        return s


def order_refund_status(p: dict, storefront_url: str) -> tuple[str, str]:
    import html as _html

    order_no = _html.escape(str(p.get("order_number") or ""))
    amount_str = _rupees(p.get("refund_amount") or 0)
    status = str(p.get("refund_status") or "PENDING").strip().upper()
    desc = str(p.get("status_description") or "").strip()
    refund_id = str(p.get("refund_id") or "").strip()
    cf_refund_id = str(p.get("cf_refund_id") or "").strip()
    arn = str(p.get("refund_arn") or "").strip()
    reason = str(p.get("reason") or "").strip()
    eta = _format_refund_date(p.get("estimated_by"))
    processed_at = _format_refund_date(p.get("processed_at"))
    created_at = _format_refund_date(p.get("created_at"))
    provider_raw = str(p.get("provider") or "Cashfree").strip()
    provider_label = {"cashfree": "Cashfree", "easebuzz": "Easebuzz"}.get(
        provider_raw.lower(), provider_raw.title()
    )

    if status == "SUCCESS":
        pill = ("REFUND PROCESSED", GREEN)
        subject = f"Refund processed · {order_no}"
        heading = "Your refund has been processed"
        lead = (
            f"Your refund of <b style='color:{INK};'>{amount_str}</b> for order "
            f"<b style='color:{INK};'>{order_no}</b> has been processed by { _html.escape(provider_label) }. "
            + (
                f"Use Bank Reference (ARN) <b style='color:{INK};'>{_html.escape(arn)}</b> if you need to check with your bank."
                if arn
                else "It should reflect in your original payment account shortly."
            )
        )
        status_label = f'<span style="color:{GREEN};font-weight:700;">Processed</span>'
    elif status == "ONHOLD":
        pill = ("REFUND ON HOLD", AMBER)
        subject = f"Refund on hold · {order_no}"
        heading = "Your refund is temporarily on hold"
        lead = (
            f"Your refund of <b style='color:{INK};'>{amount_str}</b> for order "
            f"<b style='color:{INK};'>{order_no}</b> is currently on hold"
            + (f" ({_html.escape(desc)})" if desc else "")
            + ". Our support team is monitoring it and will update you as soon as the bank releases it."
        )
        status_label = f'<span style="color:{AMBER};font-weight:700;">On Hold</span>'
    elif status in ("FAILED", "CANCELLED"):
        pill = (f"REFUND {status}", RED)
        subject = f"Refund update · {order_no}"
        heading = "Update needed on your refund"
        lead = (
            f"The refund attempt of <b style='color:{INK};'>{amount_str}</b> for order "
            f"<b style='color:{INK};'>{order_no}</b> returned status <b style='color:{RED};'>{_html.escape(status)}</b>"
            + (f" ({_html.escape(desc)})" if desc else "")
            + ". Please reply to this email or contact our support team so we can complete your refund promptly."
        )
        status_label = f'<span style="color:{RED};font-weight:700;">{_html.escape(status.title())}</span>'
    else:
        pill = ("REFUND PENDING", AMBER)
        subject = f"Refund pending with bank · {order_no}"
        heading = "Your refund has been sent to the bank"
        eta_phrase = (
            f"It should be processed by <b style='color:{INK};'>{_html.escape(eta)}</b>."
            if eta
            else "It typically reaches your original payment method within <b style='color:#3f3f46;'>5–7 business days</b>."
        )
        lead = (
            f"A refund of <b style='color:{INK};'>{amount_str}</b> for order "
            f"<b style='color:{INK};'>{order_no}</b> has been initiated via {_html.escape(provider_label)} "
            f"and sent to your bank for processing. {eta_phrase}"
        )
        status_label = (
            f'<span style="color:{AMBER};font-weight:700;">Pending'
            + (f" — {_html.escape(desc)}" if desc else " — Processing with bank")
            + "</span>"
        )

    rows: list[tuple[str, str]] = [
        ("Refund amount", f"<b style='color:{INK};'>{amount_str}</b>"),
        ("Current status", status_label),
    ]
    if eta and status in ("PENDING", "ONHOLD"):
        rows.append(("Expected credit by", f"<b style='color:{INK};'>{_html.escape(eta)}</b>"))
    if processed_at:
        rows.append(("Processed on", _html.escape(processed_at)))
    elif created_at:
        rows.append(("Initiated on", _html.escape(created_at)))
    if arn:
        rows.append((
            "Bank ARN / RRN",
            f"<span style='font-family:Menlo,Consolas,monospace;color:{INK};font-weight:600;'>{_html.escape(arn)}</span>",
        ))
    if refund_id:
        rows.append((
            "Refund ID",
            f"<span style='font-family:Menlo,Consolas,monospace;color:{INK};'>{_html.escape(refund_id)}</span>",
        ))
    if cf_refund_id:
        rows.append((
            f"{_html.escape(provider_label)} Ref #",
            f"<span style='font-family:Menlo,Consolas,monospace;color:{MUTED};'>{_html.escape(cf_refund_id)}</span>",
        ))
    if reason:
        rows.append(("Remarks", _html.escape(reason)))

    row_html = "".join(
        "<tr>"
        f"<td style='padding:8px 4px;color:{FAINT};font-size:13px;white-space:nowrap;vertical-align:top;'>{k}</td>"
        f"<td style='padding:8px 4px;color:{MUTED};font-size:13px;text-align:right;'>{v}</td>"
        "</tr>"
        for k, v in rows
    )
    details_card = (
        f"<div style='margin:20px 0 0;'><table role='presentation' width='100%' cellpadding='0' "
        f"cellspacing='0' style='border:1px solid {LINE};border-radius:12px;'>"
        f"<tr><td style='background:#fafafa;padding:9px 14px;font-size:11px;font-weight:700;"
        f"letter-spacing:1.2px;text-transform:uppercase;color:#a1a1aa;border-radius:12px 12px 0 0;'>"
        f"Live refund tracking</td></tr>"
        f"<tr><td style='padding:4px 14px;'>"
        f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0'>{row_html}</table>"
        f"</td></tr></table></div>"
    )
    track_url = (
        f"{storefront_url}/order-tracking?order={order_no}"
        if order_no
        else _order_link(storefront_url)
    )
    return (
        subject,
        _shell(
            heading,
            f"{lead}{details_card}",
            track_url,
            "Track live refund status",
            preheader=f"{amount_str} refund ({status.title()}) for order {order_no}.",
            header_meta=f"ORDER {order_no}",
            pill=pill,
        ),
    )


def order_refunded(p: dict, storefront_url: str) -> tuple[str, str]:
    return order_refund_status(p, storefront_url)


def cart_reminder(p: dict, storefront_url: str) -> tuple[str, str]:
    name = p.get("first_name") or "there"
    items = p.get("items", [])
    rows = "".join(
        f"<li style='margin:5px 0;color:{INK};'>{i.get('name','Item')} "
        f"<span style='color:{FAINT};'>— {_rupees(i.get('unit_price', 0))}</span></li>"
        for i in items[:5]
    )
    nudge = (
        "These are popular items — stock isn't guaranteed to wait for you."
        if p.get("stage") == "3d" else
        "Popular items can sell out — don't wait too long!"
    )
    body = (
        f"Hi {name}, you left something behind."
        f"<ul style='padding-left:20px;margin:16px 0;'>{rows}</ul>"
        f"<p style='color:{FAINT};font-size:13px;'>{nudge}</p>"
    )
    subject = ("Still thinking it over? Your cart is waiting" if p.get("stage") == "3d"
               else "You left items in your cart")
    return subject, _shell(
        "Your cart is waiting", body, f"{storefront_url}/cart", "Return to cart",
        preheader="Complete your purchase — your items are reserved for a short while.",
        pill=("CART REMINDER", AMBER),
    )


def password_reset(p: dict, storefront_url: str) -> tuple[str, str]:
    body = (
        "We received a request to reset the password for your ELEKTRIX account."
        "<br/><br/>This link is valid for <b style='color:#3f3f46;'>30 minutes</b> and "
        "can be used only once.<br/><br/>"
        f"<div style='background:#fffbeb;border:1px solid #fde68a;border-radius:12px;"
        f"padding:12px 16px;font-size:13px;color:{AMBER};margin-top:18px;'>"
        "Didn't request this? You can safely ignore this email — your password stays unchanged."
        "</div>"
    )
    link = f"{storefront_url}/reset-password?token={p.get('token','')}"
    return "Reset your ELEKTRIX password", _shell(
        "Password reset", body, link, "Reset password",
        preheader="A password reset was requested for your account. Link valid 30 minutes.",
        pill=("SECURITY", AMBER),
    )


def welcome(p: dict, storefront_url: str) -> tuple[str, str]:
    name = p.get("first_name") or "there"
    perks = "".join(
        f"<tr><td style='padding:7px 0;color:{MUTED};font-size:14px;'>"
        f"<span style='color:{GREEN};font-weight:700;'>&nbsp;✓&nbsp;</span>{t}</td></tr>"
        for t in (
            "Faster checkout with saved addresses",
            "Live order tracking from our Bihar warehouse",
            "Member-only coupons and festival offers",
        )
    )
    body = (
        f"Hi {name}, welcome to ELEKTRIX — India's premier E-commerce marketplace. "
        "Your account is ready. Here's what you can do with it:"
        f"<table role='presentation' cellpadding='0' cellspacing='0' style='margin:14px 0 0;'>{perks}</table>"
    )
    return "Welcome to ELEKTRIX ⚡", _shell(
        "Welcome to ELEKTRIX!", body, f"{storefront_url}/shop", "Start shopping",
        preheader="Your account is ready — faster checkout, live tracking, member offers.",
        pill=("ACCOUNT READY", GREEN),
    )


def otp_login(p: dict, storefront_url: str) -> tuple[str, str]:
    code = p.get("code", "")
    if p.get("requested_phone"):
        intro = (
            f"We couldn't send an SMS to your number ending in {p.get('phone_last4') or '****'} "
            "right now, so your sign-in code is below — it works the same way."
            "<br/><br/>"
        )
    else:
        intro = ""
    body = (
        f"{intro}Use this one-time code to sign in to your ELEKTRIX account:"
        f"<div style='margin:24px auto 20px;max-width:320px;text-align:center;background:{PAPER};"
        f"border:1px solid {LINE};border-radius:14px;padding:20px 10px;'>"
        f"<div style='font-size:34px;letter-spacing:10px;padding-left:10px;font-weight:700;color:{INK};'>"
        f"{code}</div>"
        f"<div style='margin-top:8px;font-size:11px;color:{FAINT};letter-spacing:1px;'>"
        "EXPIRES IN 10 MINUTES</div></div>"
        "This code is single-use. "
        f"<span style='color:{FAINT};'>Never share it with anyone — the ELEKTRIX team "
        "will never ask for it.</span>"
    )
    return "Your ELEKTRIX sign-in code", _shell(
        "One-time sign-in code", body,
        preheader=f"Your ELEKTRIX sign-in code is {code}. It expires in 10 minutes.",
        pill=("VERIFICATION", GREEN),
    )


def otp_register(p: dict, storefront_url: str) -> tuple[str, str]:
    code = p.get("code", "")
    first_name = (p.get("first_name") or "").strip()
    greeting = f"Hi {first_name},<br/><br/>" if first_name else ""
    body = (
        f"{greeting}Thank you for signing up with ELEKTRIX. Use this one-time code to verify your email and activate your account:"
        f"<div style='margin:24px auto 20px;max-width:320px;text-align:center;background:{PAPER};"
        f"border:1px solid {LINE};border-radius:14px;padding:20px 10px;'>"
        f"<div style='font-size:34px;letter-spacing:10px;padding-left:10px;font-weight:700;color:{INK};'>"
        f"{code}</div>"
        f"<div style='margin-top:8px;font-size:11px;color:{FAINT};letter-spacing:1px;'>"
        "EXPIRES IN 10 MINUTES</div></div>"
        "This code is single-use. "
        f"<span style='color:{FAINT};'>Never share it with anyone — the ELEKTRIX team "
        "will never ask for it.</span>"
    )
    return "Your ELEKTRIX verification code", _shell(
        "Verify your email", body,
        preheader=f"Your ELEKTRIX verification code is {code}. It expires in 10 minutes.",
        pill=("VERIFICATION", GREEN),
    )


def low_stock_alert(p: dict, storefront_url: str) -> tuple[str, str]:
    """Internal staff digest — delivered to the admin@ alias by the worker."""
    items = p.get("items", [])
    rows = "".join(
        f"<tr>"
        f"<td style='padding:10px 4px;border-bottom:1px solid {LINE};color:{INK};font-size:14px;'>"
        f"{i.get('name','')}"
        + (f" <span style='color:{FAINT};font-size:12px;'>({i['sku']})</span>" if i.get("sku") else "")
        + "</td>"
        f"<td style='padding:10px 4px;border-bottom:1px solid {LINE};text-align:center;"
        f"font-weight:700;color:{RED};'>{i.get('available', 0)}</td>"
        f"<td style='padding:10px 4px;border-bottom:1px solid {LINE};text-align:center;"
        f"color:{FAINT};'>{i.get('threshold', 0)}</td>"
        "</tr>"
        for i in items[:20]
    )
    body = (
        f"<b style='color:{INK};'>{p.get('count', len(items))}</b> product(s) are at or below "
        "their low-stock threshold and need restocking:"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
        f"style='margin:18px 0 8px;border:1px solid {LINE};border-radius:12px;border-collapse:separate;'>"
        "<tr style='background:#fafafa;'>"
        "<th style='padding:10px 4px;text-align:left;font-size:11px;color:#a1a1aa;"
        "letter-spacing:1.2px;text-transform:uppercase;'>Product</th>"
        "<th style='padding:10px 4px;text-align:center;font-size:11px;color:#a1a1aa;"
        "letter-spacing:1.2px;text-transform:uppercase;'>Available</th>"
        "<th style='padding:10px 4px;text-align:center;font-size:11px;color:#a1a1aa;"
        "letter-spacing:1.2px;text-transform:uppercase;'>Threshold</th>"
        f"</tr>{rows}</table>"
        "Restock soon so listings don't go dark."
    )
    return "Low stock alert: restock needed", _shell(
        "Low stock alert", body, f"{storefront_url}/shop", "View storefront",
        preheader=f"{p.get('count', len(items))} products need restocking.",
        pill=("INVENTORY", AMBER),
    )


def weekly_digest(p: dict, storefront_url: str) -> tuple[str, str]:
    """Internal staff digest — delivered to the admin@ alias by the worker."""
    def _rupees2(v):
        return f"₹{round(v / 100):,}"

    rows = [
        ("Orders placed", str(p.get("orders", 0))),
        ("Revenue (excl. pending/cancelled)", _rupees2(p.get("revenue", 0))),
        ("Cancelled orders", str(p.get("cancelled", 0))),
        ("New customers", str(p.get("new_customers", 0))),
        ("Failed payments", str(p.get("failed_payments", 0))),
        ("Abandoned-cart value", _rupees2(p.get("abandoned_value", 0))),
        ("Open support tickets", str(p.get("tickets", 0))),
        ("Low-stock products", str(p.get("low_stock", 0))),
    ]
    trs = "".join(
        f"<tr><td style='padding:10px 4px;border-bottom:1px solid {LINE};color:{MUTED};"
        f"font-size:14px;'>{k}</td>"
        f"<td style='padding:10px 4px;border-bottom:1px solid {LINE};text-align:right;"
        f"font-weight:700;color:{INK};font-size:14px;'>{v}</td></tr>"
        for k, v in rows
    )
    body = (
        "Here is how ELEKTRIX performed over the last 7 days:"
        f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
        f"style='margin:18px 0 8px;border:1px solid {LINE};border-radius:12px;border-collapse:separate;'>"
        f"{trs}</table>"
    )
    return "Your weekly ELEKTRIX recap", _shell(
        "Weekly business recap", body, f"{storefront_url}", "Open the storefront",
        preheader="Your store's week at a glance.",
        pill=("WEEKLY RECAP", GREEN),
    )


def marketing_broadcast(p: dict, storefront_url: str) -> tuple[str, str]:
    """Campaign mail from the hello@ alias: custom copy + optional coupon."""
    name = p.get("first_name") or "there"
    coupon = p.get("coupon")
    coupon_html = ""
    if coupon:
        value = (
            f"{coupon['discount_value']}% OFF"
            if coupon["discount_type"] == "PERCENTAGE"
            else f"₹{round(coupon['discount_value'] / 100):,} OFF"
        )
        min_order = (
            f" on orders above ₹{round(coupon['min_order_amount'] / 100):,}"
            if coupon.get("min_order_amount") else ""
        )
        coupon_html = (
            "<div style='margin:24px auto 6px;max-width:340px;text-align:center;'>"
            "<div style='font-size:26px;letter-spacing:6px;font-weight:700;"
            f"color:{AMBER};text-align:center;padding:16px 10px;background:#fffbeb;"
            "border:2px dashed #f59e0b;border-radius:14px;'>"
            f"{coupon['code']}</div>"
            "<p style='margin:10px 0 0;text-align:center;color:#6b7280;font-size:13px;'>"
            f"{value}{min_order} — valid for a limited time.</p></div>"
        )
    body = (
        f"Hi {name},"
        f"<br/><br/>{p.get('message', '').replace(chr(10), '<br/>')}"
        f"{coupon_html}"
    )
    subject = p.get("subject") or "A little something from ELEKTRIX"
    return subject, _shell(
        subject, body, f"{storefront_url}/shop", "Shop now",
        preheader=(p.get("message", "") or subject)[:120],
        pill=("FROM ELEKTRIX", GREEN),
    )


def seller_welcome(p: dict, storefront_url: str) -> tuple[str, str]:
    """Seller Central credentials email — sent when staff provision or approve
    a merchant account. The temporary password is the only way in until the
    seller changes it, so the credential box is deliberately prominent."""
    name = p.get("contact_person") or "Merchant"
    business = p.get("business_name", "")
    email = p.get("email", "")
    password = p.get("temporary_password", "")
    login_url = p.get("login_url") or "https://sell.elektrix.in/login"
    body = (
        f"Hello <b style='color:{INK};'>{name}</b>, your merchant account for "
        f"<b style='color:{INK};'>{business}</b> is ready. Sign in to Seller Central "
        "to add your products, set prices and stock, and pack customer orders."
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
        "style='margin:22px 0 0;border:1px solid "
        f"{LINE};border-radius:12px;border-collapse:separate;'>"
        "<tr><td colspan='2' style='background:#fafafa;padding:9px 14px;font-size:11px;"
        "font-weight:700;letter-spacing:1.2px;text-transform:uppercase;color:#a1a1aa;"
        "border-radius:12px 12px 0 0;'>Your sign-in credentials</td></tr>"
        "<tr><td style='padding:10px 14px;color:"
        f"{FAINT};font-size:13px;white-space:nowrap;'>Login portal</td>"
        f"<td style='padding:10px 14px;font-size:13px;text-align:right;word-break:break-all;'>"
        f"<a href='{login_url}' style='color:{INK};font-weight:600;'>sell.elektrix.in/login</a></td></tr>"
        "<tr><td style='padding:10px 14px;border-top:1px solid "
        f"{LINE};color:{FAINT};font-size:13px;white-space:nowrap;'>Registered email</td>"
        f"<td style='padding:10px 14px;border-top:1px solid {LINE};font-size:13px;"
        f"text-align:right;color:{INK};word-break:break-all;'>{email}</td></tr>"
        "<tr><td style='padding:10px 14px;border-top:1px solid "
        f"{LINE};color:{FAINT};font-size:13px;white-space:nowrap;'>Temporary password</td>"
        f"<td style='padding:10px 14px;border-top:1px solid {LINE};font-size:13px;text-align:right;word-break:break-all;'>"
        f"<span style='font-family:Menlo,Consolas,monospace;letter-spacing:0.4px;"
        f"color:{INK};'>{password}</span></td></tr>"
        "</table>"
        "<div style='margin:14px 0 0;background:#fffbeb;border:1px solid #fde68a;"
        "border-radius:12px;padding:12px 16px;font-size:13px;color:"
        f"{AMBER};'>"
        "Please change this password when you first sign in — it is for your account's security.</div>"
        "<p style='margin:16px 0 0;color:"
        f"{MUTED};'>Once signed in: add your products and set prices, keep stock up to date, "
        "and mark orders as <b style='color:"
        f"{INK};'>Packed</b> when they are ready for courier pickup.</p>"
    )
    return f"Your ELEKTRIX Seller Central account is ready", _shell(
        "Welcome to Seller Central", body, login_url, "Sign in to Seller Central",
        preheader=f"Credentials for {business} — change the temporary password at first sign-in.",
        header_meta="SELLER CENTRAL",
        pill=("ACCOUNT READY", GREEN),
    )


def seller_application(p: dict, storefront_url: str) -> tuple[str, str]:
    """Internal staff alert — a new merchant applied via the storefront."""
    rows_html = "".join(
        f"<tr><td style='padding:8px 4px;border-bottom:1px solid {LINE};color:{FAINT};"
        f"font-size:13px;white-space:nowrap;'>{k}</td>"
        f"<td style='padding:8px 4px;border-bottom:1px solid {LINE};color:{INK};"
        f"font-size:13px;text-align:right;'>{v}</td></tr>"
        for k, v in (
            ("Business", p.get("business_name", "—")),
            ("Contact person", p.get("name", "—")),
            ("Email", p.get("email", "—")),
            ("Phone", p.get("phone", "—")),
            ("Location", f"{p.get('city', '—')}, {p.get('state') or 'IN'} — {p.get('pincode', '')}"),
            ("GSTIN", p.get("gstin") or "Not provided"),
            ("Category", p.get("category") or "General"),
        )
    )
    body = (
        "A new merchant has applied to sell on ELEKTRIX and is waiting for approval:"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
        "style='margin:18px 0 0;border:1px solid "
        f"{LINE};border-radius:12px;border-collapse:separate;'>"
        f"<tr><td style='background:#fafafa;padding:9px 14px;font-size:11px;font-weight:700;"
        f"letter-spacing:1.2px;text-transform:uppercase;color:#a1a1aa;"
        f"border-radius:12px 12px 0 0;'>Application details</td></tr>"
        f"<tr><td style='padding:4px 14px;'>"
        f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0'>{rows_html}</table>"
        f"</td></tr></table>"
    )
    return f"New seller application: {p.get('business_name', '')}", _shell(
        "New seller application", body, "https://admin.elektrix.in/sellers",
        "Review and approve seller",
        preheader=f"{p.get('business_name', 'A merchant')} ({p.get('city', '')}) applied to sell.",
        header_meta="SELLERS",
        pill=("REVIEW NEEDED", AMBER),
    )


def _seller_items_table(items: list) -> str:
    """The seller's own lines from a shared order (not the customer's total)."""
    if not items:
        return ""
    rows = "".join(
        "<tr>"
        f"<td style='padding:10px 4px;border-bottom:1px solid {LINE};color:{INK};font-size:14px;'>"
        f"{i.get('name', 'Item')}</td>"
        f"<td style='padding:10px 4px;border-bottom:1px solid {LINE};text-align:center;"
        f"color:{MUTED};font-size:14px;'>{i.get('qty', 1)}</td>"
        f"<td style='padding:10px 4px;border-bottom:1px solid {LINE};text-align:right;"
        f"color:{INK};font-size:14px;font-weight:600;'>"
        f"{_rupees(i.get('unit_price', 0) * i.get('qty', 1))}</td>"
        "</tr>"
        for i in items
    )
    total = sum(i.get("unit_price", 0) * i.get("qty", 1) for i in items)
    return (
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
        "style='margin:18px 0 0;border:1px solid "
        f"{LINE};border-radius:12px;border-collapse:separate;'>"
        "<tr style='background:#fafafa;'>"
        "<th style='padding:10px 4px;text-align:left;font-size:11px;color:#a1a1aa;"
        "letter-spacing:1.2px;text-transform:uppercase;'>Item</th>"
        "<th style='padding:10px 4px;text-align:center;font-size:11px;color:#a1a1aa;"
        "letter-spacing:1.2px;text-transform:uppercase;'>Qty</th>"
        "<th style='padding:10px 4px;text-align:right;font-size:11px;color:#a1a1aa;"
        "letter-spacing:1.2px;text-transform:uppercase;'>Amount</th>"
        f"</tr>{rows}"
        "<tr><td colspan='2' style='padding:12px 4px;text-align:right;color:#3f3f46;"
        f"font-size:13px;'>Your line total</td>"
        f"<td style='padding:12px 4px;text-align:right;color:{INK};font-size:13px;'>{_rupees(total)}</td></tr>"
        "</table>"
    )


def seller_order_new(p: dict, storefront_url: str) -> tuple[str, str]:
    """A payment-confirmed order containing this seller's items just landed in
    their packing queue. Fires for COD at placement and prepaid at capture —
    never for unpaid orders."""
    body = (
        f"Hi <b style='color:{INK};'>{p.get('business_name', 'Merchant')}</b>, a new "
        "order with your products has been confirmed and is waiting in your "
        "Orders-to-pack queue."
        f"{_seller_items_table(p.get('items', []))}"
        f"<p style='margin:14px 0 0;color:{MUTED};'>Pack the items and mark them "
        f"<b style='color:{INK};'>Packed</b> so the courier pickup can be arranged.</p>"
    )
    return f"New order to pack: {p.get('order_number', '')}", _shell(
        "New order in your queue", body, "https://sell.elektrix.in/orders",
        "Open Orders to pack",
        preheader=f"Order {p.get('order_number', '')} is waiting for packing.",
        header_meta=f"ORDER {p.get('order_number', '')}",
        pill=("NEW ORDER", AMBER),
    )


def seller_order_shipped(p: dict, storefront_url: str) -> tuple[str, str]:
    tracking = (
        f"<div style='margin:18px 0 0;background:{PAPER};border:1px solid {LINE};"
        f"border-radius:12px;padding:14px 18px;font-size:14px;color:{MUTED};'>"
        f"AWB: <b style='color:{INK};letter-spacing:0.5px;'>{p.get('tracking_number', '')}</b></div>"
        if p.get("tracking_number") else ""
    )
    body = (
        f"Order <b style='color:{INK};'>{p.get('order_number', '')}</b> containing your "
        "items has shipped — the customer can now track it." + tracking
    )
    return f"Shipped · {p.get('order_number', '')}", _shell(
        "Your items are on the way", body, "https://sell.elektrix.in/orders", "View order",
        preheader=f"Order {p.get('order_number', '')} has shipped.",
        header_meta=f"ORDER {p.get('order_number', '')}",
        pill=("SHIPPED", AMBER),
    )


def seller_order_delivered(p: dict, storefront_url: str) -> tuple[str, str]:
    body = (
        f"Order <b style='color:{INK};'>{p.get('order_number', '')}</b> containing your "
        "items has been delivered. COD amounts are settled with your next payout."
        if p.get("is_cod") else
        f"Order <b style='color:{INK};'>{p.get('order_number', '')}</b> containing your "
        "items has been delivered."
    )
    return f"Delivered · {p.get('order_number', '')}", _shell(
        "Delivered", body, "https://sell.elektrix.in/orders", "View order",
        preheader=f"Order {p.get('order_number', '')} was delivered.",
        header_meta=f"ORDER {p.get('order_number', '')}",
        pill=("DELIVERED", GREEN),
    )


def seller_order_cancelled(p: dict, storefront_url: str) -> tuple[str, str]:
    body = (
        f"Order <b style='color:{INK};'>{p.get('order_number', '')}</b> containing your "
        "items was cancelled before dispatch. The reserved units have been released "
        "back to your stock — no action is needed."
        f"{_seller_items_table(p.get('items', []))}"
    )
    return f"Order cancelled · {p.get('order_number', '')}", _shell(
        "Order cancelled", body, "https://sell.elektrix.in/orders", "View queue",
        preheader=f"Order {p.get('order_number', '')} was cancelled — stock released.",
        header_meta=f"ORDER {p.get('order_number', '')}",
        pill=("CANCELLED", RED),
    )


def seller_order_refunded(p: dict, storefront_url: str) -> tuple[str, str]:
    reason = p.get("reason") or "customer refund"
    body = (
        f"A refund of <b style='color:{INK};'>{_rupees(p.get('refund_amount', 0))}</b> was "
        f"issued for order <b style='color:{INK};'>{p.get('order_number', '')}</b> "
        f"({reason}). Your listing amounts for this order are reversed from the "
        "settlement — the restocked units are live again."
        f"{_seller_items_table(p.get('items', []))}"
    )
    return f"Refund processed · {p.get('order_number', '')}", _shell(
        "Refund processed", body, "https://sell.elektrix.in/orders", "View queue",
        preheader=f"{_rupees(p.get('refund_amount', 0))} refunded on {p.get('order_number', '')}.",
        header_meta=f"ORDER {p.get('order_number', '')}",
        pill=("REFUND PROCESSED", RED),
    )


_RETURN_REASON_LABELS = {
    "DAMAGED": "Physically damaged",
    "DEFECTIVE": "Defective / not working",
    "WRONG_ITEM": "Wrong item received",
    "NOT_AS_DESCRIBED": "Not as described",
}


def _esc(val: object) -> str:
    import html as _html
    return _html.escape(str(val or ""), quote=True)


def _return_summary_card(p: dict) -> str:
    reason_label = _RETURN_REASON_LABELS.get(str(p.get("reason") or "").upper(), str(p.get("reason") or "—"))
    item_line = _esc(p.get("product_name") or "Item")
    if p.get("variant_name"):
        item_line += f" ({_esc(p['variant_name'])})"
    rows = [
        ("Return ID", f"<span style='font-family:Menlo,Consolas,monospace;color:{INK};font-weight:700;'>{_esc(p.get('return_number') or '—')}</span>"),
        ("Order", _esc(p.get("order_number") or "—")),
        ("Item", f"{item_line} &times; {int(p.get('qty') or 1)}"),
        ("Reason", _esc(reason_label)),
    ]
    if p.get("refund_amount") is not None:
        rows.append(("Refund amount", f"<b style='color:{INK};'>{_rupees(p.get('refund_amount', 0))}</b>"))
    if p.get("pickup_tracking"):
        rows.append(("Pickup AWB", f"<span style='font-family:Menlo,Consolas,monospace;color:{INK};'>{_esc(p['pickup_tracking'])}</span>"))
    trs = "".join(
        "<tr>"
        f"<td style='padding:9px 4px;border-bottom:1px solid {LINE};color:{FAINT};font-size:13px;white-space:nowrap;'>{k}</td>"
        f"<td style='padding:9px 4px;border-bottom:1px solid {LINE};color:{INK};font-size:13px;text-align:right;'>{v}</td>"
        "</tr>"
        for k, v in rows
    )
    return (
        f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
        f"style='margin:18px 0 6px;border:1px solid {LINE};border-radius:12px;border-collapse:separate;'>"
        f"<tr><td style='padding:4px 14px;'>"
        f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0'>{trs}</table>"
        f"</td></tr></table>"
    )


def return_requested(p: dict, storefront_url: str) -> tuple[str, str]:
    note = (
        f"<p style='margin:14px 0 0;font-size:13px;color:{FAINT};'>Your note: &ldquo;{_esc(p['customer_note'])}&rdquo;</p>"
        if p.get("customer_note") else ""
    )
    body = (
        f"We've received your return request for order <b style='color:{INK};'>{_esc(p.get('order_number', ''))}</b>. "
        "Our team will review it within 24–48 hours and arrange reverse pickup once approved."
        f"{_return_summary_card(p)}{note}"
    )
    return f"Return request received · {_esc(p.get('return_number', ''))}", _shell(
        "Return request received", body, _order_link(storefront_url), "View order",
        preheader=f"Return {_esc(p.get('return_number', ''))} received for order {_esc(p.get('order_number', ''))}.",
        header_meta=f"RETURN {_esc(p.get('return_number', ''))}",
        pill=("RETURN REQUESTED", AMBER),
    )


def return_approved(p: dict, storefront_url: str) -> tuple[str, str]:
    note = (
        f"<p style='margin:14px 0 0;font-size:13px;color:{MUTED};'>Note from ELEKTRIX: {_esc(p['resolution_note'])}</p>"
        if p.get("resolution_note") else ""
    )
    body = (
        f"Your return request <b style='color:{INK};'>{_esc(p.get('return_number', ''))}</b> for order "
        f"<b style='color:{INK};'>{_esc(p.get('order_number', ''))}</b> has been approved. "
        "Please keep the item in its original packaging with all accessories — we'll schedule courier pickup shortly."
        f"{_return_summary_card(p)}{note}"
    )
    return f"Return approved · {_esc(p.get('return_number', ''))}", _shell(
        "Return approved", body, _order_link(storefront_url), "View order",
        preheader=f"Return {_esc(p.get('return_number', ''))} approved — pickup details coming soon.",
        header_meta=f"RETURN {_esc(p.get('return_number', ''))}",
        pill=("APPROVED", GREEN),
    )


def return_pickup_scheduled(p: dict, storefront_url: str) -> tuple[str, str]:
    body = (
        f"Reverse pickup has been scheduled for your return <b style='color:{INK};'>{_esc(p.get('return_number', ''))}</b> "
        f"(order <b style='color:{INK};'>{_esc(p.get('order_number', ''))}</b>). "
        "Please hand over the packed item to the courier executive; your refund will be issued after inspection at our warehouse."
        f"{_return_summary_card(p)}"
    )
    return f"Pickup scheduled · {_esc(p.get('return_number', ''))}", _shell(
        "Return pickup scheduled", body, _order_link(storefront_url), "Track order",
        preheader=f"Courier pickup scheduled for return {_esc(p.get('return_number', ''))}.",
        header_meta=f"RETURN {_esc(p.get('return_number', ''))}",
        pill=("PICKUP SCHEDULED", AMBER),
    )


def return_rejected(p: dict, storefront_url: str) -> tuple[str, str]:
    reason = _esc(p.get("resolution_note") or "Does not meet return eligibility criteria.")
    body = (
        f"We reviewed return request <b style='color:{INK};'>{_esc(p.get('return_number', ''))}</b> for order "
        f"<b style='color:{INK};'>{_esc(p.get('order_number', ''))}</b>, and unfortunately we can't approve it."
        f"<div style='margin:16px 0 0;background:#fef2f2;border:1px solid #fecaca;border-radius:12px;"
        f"padding:14px 16px;font-size:14px;color:{RED};'><b>Reason:</b> {reason}</div>"
        f"<p style='margin:14px 0 0;font-size:13px;color:{MUTED};'>If you have additional photos or details, reply to this email or contact support@elektrix.in.</p>"
    )
    return f"Return update · {_esc(p.get('return_number', ''))}", _shell(
        "Return request declined", body, f"{SITE}/support", "Contact support",
        preheader=f"Update on return {_esc(p.get('return_number', ''))}.",
        header_meta=f"RETURN {_esc(p.get('return_number', ''))}",
        pill=("DECLINED", RED),
    )


def return_refunded(p: dict, storefront_url: str) -> tuple[str, str]:
    is_cod = str(p.get("payment_method") or "").upper() == "COD"
    payout_note = (
        "Since this was a Cash on Delivery order, our team has recorded your refund for bank/UPI settlement."
        if is_cod else
        "It typically reaches your original payment method within <b style='color:#3f3f46;'>5–7 business days</b>, depending on your bank."
    )
    body = (
        f"We've received your returned item and issued a refund of "
        f"<b style='color:{INK};'>{_rupees(p.get('refund_amount', 0))}</b> for return "
        f"<b style='color:{INK};'>{_esc(p.get('return_number', ''))}</b> "
        f"(order <b style='color:{INK};'>{_esc(p.get('order_number', ''))}</b>). {payout_note}"
        f"{_return_summary_card(p)}"
    )
    return f"Return refunded · {_esc(p.get('return_number', ''))}", _shell(
        "Return refund processed", body, _order_link(storefront_url), "View order",
        preheader=f"{_rupees(p.get('refund_amount', 0))} refunded for return {_esc(p.get('return_number', ''))}.",
        header_meta=f"RETURN {_esc(p.get('return_number', ''))}",
        pill=("REFUNDED", GREEN),
    )


def seller_return_requested(p: dict, storefront_url: str) -> tuple[str, str]:
    items = [{"name": p.get("product_name", "Item"), "qty": p.get("qty", 1), "unit_price": p.get("unit_price", 0)}]
    reason_label = _RETURN_REASON_LABELS.get(str(p.get("reason") or "").upper(), str(p.get("reason") or "—"))
    note = (
        f"<p style='margin:12px 0 0;font-size:13px;color:{FAINT};'>Customer note: &ldquo;{_esc(p['customer_note'])}&rdquo;</p>"
        if p.get("customer_note") else ""
    )
    body = (
        f"Hi <b style='color:{INK};'>{_esc(p.get('business_name', 'Merchant'))}</b>, a customer requested a return "
        f"(<b style='color:{INK};'>{_esc(p.get('return_number', ''))}</b>) for order "
        f"<b style='color:{INK};'>{_esc(p.get('order_number', ''))}</b>. Reason: <b style='color:{INK};'>{_esc(reason_label)}</b>."
        f"{_seller_items_table(items)}{note}"
        f"<p style='margin:14px 0 0;color:{MUTED};'>ELEKTRIX ops is reviewing this request — no packing action is needed.</p>"
    )
    return f"Return requested · {_esc(p.get('return_number', ''))}", _shell(
        "Customer return requested", body, "https://sell.elektrix.in/returns", "View returns",
        preheader=f"Return {_esc(p.get('return_number', ''))} opened for {_esc(p.get('product_name', 'your item'))}.",
        header_meta=f"RETURN {_esc(p.get('return_number', ''))}",
        pill=("RETURN REQUESTED", AMBER),
    )


def seller_return_approved(p: dict, storefront_url: str) -> tuple[str, str]:
    items = [{"name": p.get("product_name", "Item"), "qty": p.get("qty", 1), "unit_price": p.get("unit_price", 0)}]
    body = (
        f"Return <b style='color:{INK};'>{_esc(p.get('return_number', ''))}</b> on order "
        f"<b style='color:{INK};'>{_esc(p.get('order_number', ''))}</b> has been approved by ELEKTRIX ops. "
        "Reverse pickup is being coordinated; stock will restock once the item is received and inspected."
        f"{_seller_items_table(items)}"
    )
    return f"Return approved · {_esc(p.get('return_number', ''))}", _shell(
        "Return approved", body, "https://sell.elektrix.in/returns", "View returns",
        preheader=f"Return {_esc(p.get('return_number', ''))} approved.",
        header_meta=f"RETURN {_esc(p.get('return_number', ''))}",
        pill=("RETURN APPROVED", AMBER),
    )


def seller_return_refunded(p: dict, storefront_url: str) -> tuple[str, str]:
    items = [{"name": p.get("product_name", "Item"), "qty": p.get("qty", 1), "unit_price": p.get("unit_price", 0)}]
    body = (
        f"Returned units for <b style='color:{INK};'>{_esc(p.get('return_number', ''))}</b> "
        f"(order <b style='color:{INK};'>{_esc(p.get('order_number', ''))}</b>) have been received and a refund of "
        f"<b style='color:{INK};'>{_rupees(p.get('refund_amount', 0))}</b> was issued. "
        "The returned quantity has been restocked to your inventory and reversed from settlement."
        f"{_seller_items_table(items)}"
    )
    return f"Return refunded · {_esc(p.get('return_number', ''))}", _shell(
        "Return received & refunded", body, "https://sell.elektrix.in/returns", "View returns",
        preheader=f"{_rupees(p.get('refund_amount', 0))} refunded on return {_esc(p.get('return_number', ''))}.",
        header_meta=f"RETURN {_esc(p.get('return_number', ''))}",
        pill=("REFUNDED", RED),
    )


def stock_alert_subscribed(p: dict, storefront_url: str) -> tuple[str, str]:
    product_name = _esc(p.get("product_name") or "your requested item")
    slug = _esc(p.get("slug") or "")
    product_url = f"{storefront_url}/product/{slug}" if slug else f"{storefront_url}/shop"
    greet = f"Hi {_esc(p.get('first_name'))}," if p.get("first_name") else "Hi,"
    body = (
        f"{greet}<br /><br />"
        f"Your restock alert is active for <b style='color:{INK};'>{product_name}</b>. "
        "We'll message you on WhatsApp and send an email the moment stock returns."
    )
    return f"Restock alert active · {product_name}", _shell(
        "Restock alert confirmed",
        body,
        product_url,
        "View product",
        preheader=f"We'll notify you as soon as {product_name} is back in stock.",
        pill=("ALERT SET", GREEN),
    )


def product_back_in_stock(p: dict, storefront_url: str) -> tuple[str, str]:
    product_name = _esc(p.get("product_name") or "Your requested item")
    slug = _esc(p.get("slug") or "")
    product_url = f"{storefront_url}/product/{slug}" if slug else f"{storefront_url}/shop"
    greet = f"Hi {_esc(p.get('first_name'))}," if p.get("first_name") else "Hi,"
    body = (
        f"{greet}<br /><br />"
        f"<b style='color:{INK};'>{product_name}</b> is available to order again on ELEKTRIX. "
        "Stock is limited — check availability and place your order below."
    )
    return f"{product_name} is back in stock", _shell(
        "Back in stock",
        body,
        product_url,
        "Shop now",
        preheader=f"{product_name} is back in stock on ELEKTRIX.",
        pill=("IN STOCK", GREEN),
    )


TEMPLATES = {
    "order.created": order_created,
    "payment.captured": payment_captured,
    "payment.failed": payment_failed,
    "order.shipped": order_shipped,
    "order.out_for_delivery": order_out_for_delivery,
    "order.delivered": order_delivered,
    "order.cancelled": order_cancelled,
    "order.refunded": order_refunded,
    "order.refund_status": order_refund_status,
    "auth.password_reset": password_reset,
    "auth.welcome": welcome,
    "auth.otp_login": otp_login,
    "auth.otp_register": otp_register,
    "cart.reminder": cart_reminder,
    "inventory.low_stock": low_stock_alert,
    "admin.weekly_digest": weekly_digest,
    "marketing.broadcast": marketing_broadcast,
    "seller.welcome": seller_welcome,
    "seller.application": seller_application,
    "seller.order.new": seller_order_new,
    "seller.order.shipped": seller_order_shipped,
    "seller.order.delivered": seller_order_delivered,
    "seller.order.cancelled": seller_order_cancelled,
    "seller.order.refunded": seller_order_refunded,
    "return.requested": return_requested,
    "return.approved": return_approved,
    "return.pickup_scheduled": return_pickup_scheduled,
    "return.rejected": return_rejected,
    "return.refunded": return_refunded,
    "seller.return.requested": seller_return_requested,
    "seller.return.approved": seller_return_approved,
    "seller.return.refunded": seller_return_refunded,
    "stock_alert.subscribed": stock_alert_subscribed,
    "product.back_in_stock": product_back_in_stock,
}
