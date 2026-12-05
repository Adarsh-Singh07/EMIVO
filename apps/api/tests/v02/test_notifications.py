"""Notifications: outbox event → worker dispatch → in-app row + email send,
unread counts, mark-read. Coupons public validate + users/me profile."""
import uuid

import pytest

from conftest import ADDRESS, add_to_cart, get_store_products, register_and_login

pytestmark = pytest.mark.asyncio


async def _pending_events():
    from sqlalchemy import text
    from core.database import async_session_maker
    async with async_session_maker() as s:
        rows = (await s.execute(text(
            "SELECT id FROM outbox_events WHERE status = 'pending' ORDER BY created_at LIMIT 500"
        ))).fetchall()
        return [str(r[0]) for r in rows]


async def test_outbox_worker_delivers_notifications(client):
    buyer = await register_and_login(client, 800001)
    products = await get_store_products(client, in_stock=True)
    await add_to_cart(client, buyer, products["items"][0]["id"], 1)
    r = await client.post("/api/v1/orders/checkout", headers=buyer["headers"],
                          json={"shipping_address": ADDRESS, "payment_method": "COD"})
    assert r.status_code == 201

    events = await _pending_events()
    assert events, "order.created event should be pending"

    # Run the worker dispatch (same code the ARQ cron executes)
    from modules.notifications.service import NotificationService
    from core.database import async_session_maker
    processed = 0
    async with async_session_maker() as s:
        service = NotificationService(s)
        for eid in events:
            ok = await service.process_outbox_event(eid)
            processed += 1 if ok else 0
    assert processed == len(events)

    # In-app notification center shows the order event
    r = await client.get("/api/v1/notifications", headers=buyer["headers"])
    assert r.status_code == 200
    body = r.json()
    assert body["unread_count"] >= 1
    assert any("order" in n["type"] for n in body["items"])

    # Mark one read
    nid = body["items"][0]["id"]
    r = await client.post(f"/api/v1/notifications/{nid}/read", headers=buyer["headers"])
    assert r.status_code == 200

    # Foreign notifications invisible
    other = await register_and_login(client, 800002)
    r = await client.get("/api/v1/notifications", headers=other["headers"])
    assert r.json()["unread_count"] == 0


async def test_coupon_validate_uses_token_identity(client):
    """Customer coupon validation: per-user limit check must use the JWT
    identity, and the endpoint must reject anonymous calls."""
    buyer = await register_and_login(client, 800003)
    r = await client.post("/api/v1/coupons/validate", json={
        "code": "WELCOME10", "cart_subtotal": 500000,
    })
    assert r.status_code in (401, 403)  # anonymous rejected

    r = await client.post("/api/v1/coupons/validate", headers=buyer["headers"], json={
        "code": "WELCOME10", "cart_subtotal": 500000,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["is_valid"] is True
    assert body["discount_amount"] == 50000  # 10% capped at ₹500

    r = await client.post("/api/v1/coupons/validate", headers=buyer["headers"], json={
        "code": "NOPE123", "cart_subtotal": 500000,
    })
    assert r.json()["is_valid"] is False


async def test_users_me_profile_update(client):
    buyer = await register_and_login(client, 800004)
    r = await client.put("/api/v1/users/me", headers=buyer["headers"], json={
        "first_name": "Renamed",
    })
    assert r.status_code == 200
    r = await client.get("/api/v1/users/me", headers=buyer["headers"])
    assert r.json()["first_name"] == "Renamed"


async def test_synthetic_email_skipped_and_whatsapp_uses_shipping_fullname(client, monkeypatch):
    """Outbox dispatch skips synthetic @users.elektrix.in emails (preventing
    Resend delivery_delayed) unless a real shipping_address.email exists,
    and WhatsApp pulls real first name from shipping_address.full_name."""
    from conftest import seed_phone_otp
    from sqlalchemy import text
    from core.database import async_session_maker
    from modules.notifications.service import NotificationService
    from modules.notifications.whatsapp import maybe_send_order_whatsapp, Msg91WhatsAppProvider

    suffix = uuid.uuid4().hex[:6]
    phone = f"98770{int(suffix, 16) % 100000:05d}"
    code = "616161"
    await seed_phone_otp(phone, code)
    r = await client.post("/api/v1/auth/otp/verify", json={"phone": phone, "code": code})
    assert r.status_code == 200, r.text
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    uid = (await client.get("/api/v1/users/me", headers=headers)).json()["id"]

    products = await get_store_products(client, in_stock=True)
    await add_to_cart(client, {"headers": headers}, products["items"][0]["id"], 1)
    # Create an address first -> syncs user name, then force user back to Customer
    # to verify runtime outbox/WhatsApp fallback on legacy placeholder accounts.
    co = await client.post("/api/v1/orders/checkout", headers=headers, json={
        "shipping_address": {
            "full_name": "Meera Kumari",
            "phone": phone,
            "line1": "10 Main Road",
            "city": "Patna",
            "state": "Bihar",
            "pincode": "800001",
        },
        "payment_method": "COD",
    })
    assert co.status_code == 201, co.text
    order = co.json()["order"]

    sent_emails: list[str] = []
    wa_calls: list[dict] = []

    class RecordingEmail:
        async def send_email(self, to_email, subject, html, **kw):
            sent_emails.append(to_email)
            return True

    async def fake_send_template(self, to_phone, event_type, values):
        wa_calls.append({"to": to_phone, "event": event_type, "values": values})
        return True

    import modules.notifications.whatsapp as wa_mod
    monkeypatch.setattr(wa_mod, "get_whatsapp_provider", lambda: Msg91WhatsAppProvider("k", "918092024066", {"order.created": "order_confirmed", "order.shipped": "order_shipped"}))
    monkeypatch.setattr(Msg91WhatsAppProvider, "send_template", fake_send_template)

    async with async_session_maker() as s:
        # Simulate legacy placeholder user whose user row still says Customer + @users.elektrix.in
        await s.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": uid})
        await s.execute(
            text("UPDATE users SET first_name = 'Customer', last_name = '', email = :em WHERE id = :u"),
            {"em": f"{phone}@users.elektrix.in", "u": uid},
        )
        await s.commit()

        svc = NotificationService(s)
        svc.email_provider = RecordingEmail()
        ok = await svc._dispatch("order.created", {
            "order_id": order["id"],
            "order_number": order["order_number"],
            "user_id": uid,
            "email": f"{phone}@users.elektrix.in",
            "first_name": "Customer",
            "total": order["total"],
            "payment_method": "COD",
            "items": [{"name": "Item", "qty": 1, "unit_price": order["total"]}],
        })
        assert sent_emails == []  # synthetic address skipped, not bounced via Resend
        assert len(wa_calls) == 1
        assert wa_calls[0]["values"]["customer_name"] == "Meera"

        # Now if shipping_address carries a real email, email dispatches to it cleanly
        await svc._dispatch("order.shipped", {
            "order_id": order["id"],
            "order_number": order["order_number"],
            "user_id": uid,
            "tracking_number": "",
            "shipping_address": {"full_name": "Meera Kumari", "email": f"meera.{suffix}@gmail.com"},
        })
        assert sent_emails == [f"meera.{suffix}@gmail.com"]
        assert wa_calls[-1]["values"]["tracking_number"] == order["order_number"]


async def test_seller_emails_send_to_seller_and_admin_copy(client):
    """Seller order emails go to the seller's own email plus an admin copy
    (without duplicating when the seller's email is already admin@elektrix.in,
    and skipping placeholder seller@elektrix.in)."""
    from sqlalchemy import text
    from core.database import async_session_maker
    from modules.notifications.seller_emails import maybe_queue_seller_order_emails

    products = await get_store_products(client, in_stock=True)
    product_id = products["items"][0]["id"]
    buyer = await register_and_login(client, 800010)
    await add_to_cart(client, buyer, product_id, 1)
    co = await client.post("/api/v1/orders/checkout", headers=buyer["headers"],
                           json={"shipping_address": ADDRESS, "payment_method": "COD"})
    assert co.status_code == 201, co.text
    order = co.json()["order"]

    async with async_session_maker() as s:
        sid = str(uuid.uuid4())
        await s.execute(text("""
            INSERT INTO sellers (id, name, business_name, email, status)
            VALUES (:id, 'Real Vendor', 'Vendor Co', 'vendor@vendorco.in', 'ACTIVE')
        """), {"id": sid})
        await s.execute(text("UPDATE order_items SET seller_id = :sid WHERE order_id = :oid"), {"sid": sid, "oid": order["id"]})
        await s.flush()

        queued = await maybe_queue_seller_order_emails(s, "order.shipped", {"order_id": order["id"], "order_number": order["order_number"]})
        assert queued == 2
        await s.flush()
        emails = (await s.execute(text("""
            SELECT payload->>'email' FROM outbox_events
            WHERE type = 'seller.order.shipped' AND payload->>'order_id' = :oid
        """), {"oid": order["id"]})).scalars().all()
        assert set(emails) == {"vendor@vendorco.in", "admin@elektrix.in"}

        # Placeholder seller@elektrix.in is never emailed; only admin@ receives it
        await s.execute(text("UPDATE sellers SET email = 'seller@elektrix.in' WHERE id = :sid"), {"sid": sid})
        await s.execute(text("DELETE FROM outbox_events WHERE type = 'seller.order.shipped' AND payload->>'order_id' = :oid"), {"oid": order["id"]})
        queued2 = await maybe_queue_seller_order_emails(s, "order.shipped", {"order_id": order["id"], "order_number": order["order_number"]})
        assert queued2 == 1
        await s.flush()
        emails2 = (await s.execute(text("""
            SELECT payload->>'email' FROM outbox_events
            WHERE type = 'seller.order.shipped' AND payload->>'order_id' = :oid
        """), {"oid": order["id"]})).scalars().all()
        assert emails2 == ["admin@elektrix.in"]
        await s.rollback()
