"""Customers registry (mounted router): every registered user is a customer,
CRM fields join by email, search works, and customer tokens are rejected."""
import pytest

from conftest import register_and_login

pytestmark = pytest.mark.asyncio

LIST = "/api/v1/customers/"


async def _staff_headers(client):
    from conftest import admin_login
    return await admin_login(client)


async def _uid(client, user) -> str:
    me = (await client.get("/api/v1/users/me", headers=user["headers"])).json()
    return me["id"]


async def test_customer_token_cannot_list(client):
    user = await register_and_login(client, 910020)
    r = await client.get(LIST, headers=user["headers"])
    assert r.status_code == 403, r.text


async def test_registry_lists_registered_users_realtime(client):
    staff = await _staff_headers(client)
    user = await register_and_login(client, 910021)
    uid = await _uid(client, user)

    r = await client.get(LIST, headers=staff, params={"page": 1, "page_size": 100})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["has_next"] is False and body["has_prev"] is False
    me = next((c for c in body["items"] if c["id"] == uid), None)
    assert me is not None, "registered user missing from customers registry"
    assert me["email"] == user["email"]
    assert me["name"].strip()
    assert me["suspended"] is False


async def test_registry_search_by_email_fragment(client):
    staff = await _staff_headers(client)
    user = await register_and_login(client, 910022)

    r = await client.get(LIST, headers=staff, params={"search": user["email"][:12]})
    assert r.status_code == 200, r.text
    emails = [c["email"] for c in r.json()["items"]]
    assert user["email"] in emails


async def test_get_and_crm_upsert_by_user_id(client):
    staff = await _staff_headers(client)
    user = await register_and_login(client, 910023)
    uid = await _uid(client, user)

    # Detail resolves by USER id even with no CRM row
    r = await client.get(f"/api/v1/customers/{uid}", headers=staff)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == uid
    assert r.json()["notes"] is None

    # PUT creates the CRM record keyed by email...
    r = await client.put(f"/api/v1/customers/{uid}", headers=staff, json={
        "notes": "VIP — repeat buyer", "address": "12 Mall Road, Gopalganj",
    })
    assert r.status_code == 200, r.text
    assert r.json()["notes"] == "VIP — repeat buyer"

    # ...and the list now surfaces the CRM fields
    r = await client.get(LIST, headers=staff, params={"search": user["email"]})
    assert r.json()["items"][0]["notes"] == "VIP — repeat buyer"
    assert r.json()["items"][0]["customer_id"]

    # Email (the identity join) is immutable through this endpoint
    r = await client.put(f"/api/v1/customers/{uid}", headers=staff, json={
        "email": "changed@example.com",
    })
    assert r.status_code == 422
    assert r.json()["code"] == "EMAIL_IMMUTABLE"


async def test_checkout_backfills_placeholder_phone_user_and_admin_edit(client):
    import uuid
    from conftest import get_store_products, add_to_cart, seed_phone_otp

    staff = await _staff_headers(client)
    suffix = uuid.uuid4().hex[:6]
    phone = f"98768{int(suffix, 16) % 100000:05d}"
    code = "515151"

    # Legacy-style phone-OTP login with no profile fields creates "Customer" + synthetic email
    await seed_phone_otp(phone, code)
    r = await client.post("/api/v1/auth/otp/verify", json={"phone": phone, "code": code})
    assert r.status_code == 200, r.text
    user_headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    me_before = (await client.get("/api/v1/users/me", headers=user_headers)).json()
    uid = me_before["id"]
    assert me_before["first_name"] == "Customer"
    assert me_before["email"].endswith("@users.elektrix.in")

    # Place an order with real name & checkout email
    catalog = await get_store_products(client, in_stock="true", page_size=5)
    product_id = catalog["items"][0]["id"]
    await add_to_cart(client, {"headers": user_headers}, product_id, qty=1)

    checkout_email = f"checkout.{suffix}@example.com"
    co = await client.post("/api/v1/orders/checkout", headers=user_headers, json={
        "shipping_address": {
            "full_name": "Puja Kumari",
            "phone": phone,
            "line1": "BC Road, Near Post Office",
            "city": "Patna",
            "state": "Bihar",
            "pincode": "800001",
            "email": checkout_email,
        },
        "customer_email": checkout_email,
        "payment_method": "COD",
    })
    assert co.status_code == 201, co.text
    order = co.json()["order"]
    assert order["shipping_address"]["email"] == checkout_email

    # User identity, registry list, and admin overview now show real name & email
    me_after = (await client.get("/api/v1/users/me", headers=user_headers)).json()
    assert me_after["first_name"] == "Puja"
    assert me_after["last_name"] == "Kumari"
    assert me_after["email"] == checkout_email

    list_res = await client.get(LIST, headers=staff, params={"search": phone})
    assert list_res.status_code == 200, list_res.text
    match = next((c for c in list_res.json()["items"] if c["id"] == uid), None)
    assert match is not None
    assert match["name"] == "Puja Kumari"
    assert match["email"] == checkout_email

    ov = await client.get(f"/api/v1/admin/customers/{uid}/overview", headers=staff)
    assert ov.status_code == 200, ov.text
    assert ov.json()["profile"]["first_name"] == "Puja"
    assert ov.json()["profile"]["last_name"] == "Kumari"
    assert ov.json()["profile"]["email"] == checkout_email

    # Admin full edit updates name, email, phone, password, address, and notes
    new_email = f"edited.{suffix}@example.com"
    new_phone = f"98769{int(suffix, 16) % 100000:05d}"
    new_pw = "AdminSet!99"
    patch_res = await client.patch(f"/api/v1/admin/customers/{uid}", headers=staff, json={
        "name": "Ananya Sharma",
        "email": new_email,
        "phone": new_phone,
        "password": new_pw,
        "address": "MG Road, Patna",
        "notes": "Verified VIP customer",
    })
    assert patch_res.status_code == 200, patch_res.text
    patched = patch_res.json()
    assert patched["profile"]["first_name"] == "Ananya"
    assert patched["profile"]["last_name"] == "Sharma"
    assert patched["profile"]["email"] == new_email
    assert patched["profile"]["crm"]["address"] == "MG Road, Patna"
    assert patched["profile"]["crm"]["notes"] == "Verified VIP customer"

    ov2 = await client.get(f"/api/v1/admin/customers/{uid}/overview", headers=staff)
    assert ov2.status_code == 200, ov2.text
    assert ov2.json()["profile"]["first_name"] == "Ananya"
    assert ov2.json()["profile"]["last_name"] == "Sharma"
    assert ov2.json()["profile"]["email"] == new_email
    assert ov2.json()["profile"]["crm"]["notes"] == "Verified VIP customer"

    # Edited credentials can log in
    login_res = await client.post("/api/v1/auth/login", json={
        "email": new_email,
        "password": new_pw,
    })
    assert login_res.status_code == 200, login_res.text
