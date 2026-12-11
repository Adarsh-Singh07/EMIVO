"""Integration tests for admin seller creation/approval (RLS & identity),
category CRUD, Fashion category presence, and seller subcategory creation."""
import uuid

import pytest

from conftest import register_and_login

pytestmark = pytest.mark.asyncio


def _make_seller_payload(tag: str, email: str | None = None, phone: str | None = None) -> dict:
    num = str(int(tag, 16))[:8].zfill(8)
    return {
        "name": f"Owner {tag}",
        "business_name": f"Fashion Store {tag}",
        "email": email or f"seller.{tag}@example.com",
        "phone": phone or f"98{num}",
        "city": "Patna",
        "state": "Bihar",
        "pincode": "800001",
        "address": "12 Fraser Road",
        "commission_rate": 10.0,
    }


async def test_admin_seller_endpoints_require_staff(client, buyer):
    tag = uuid.uuid4().hex[:6]
    r = await client.get("/api/v1/admin/sellers", headers=buyer["headers"])
    assert r.status_code == 403, r.text

    r = await client.post(
        "/api/v1/admin/sellers",
        json=_make_seller_payload(tag),
        headers=buyer["headers"],
    )
    assert r.status_code == 403, r.text


async def test_admin_create_seller_new_and_existing_user_and_login_isolation(client, admin):
    tag1 = uuid.uuid4().hex[:6]
    payload1 = _make_seller_payload(tag1)
    r = await client.post("/api/v1/admin/sellers", json=payload1, headers=admin)
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["status"] == "ACTIVE"
    assert created["generated_password"]

    # Seller logs in with the generated password and is NOT promoted to platform_admin
    login_r = await client.post(
        "/api/v1/seller/auth/login",
        json={"email": payload1["email"], "password": created["generated_password"]},
    )
    assert login_r.status_code == 200, login_r.text
    seller_tokens = login_r.json()
    seller_headers = {"Authorization": f"Bearer {seller_tokens['access_token']}"}
    assert "platform_admin" not in (seller_tokens.get("roles") or [])

    me_r = await client.get("/api/v1/seller/me", headers=seller_headers)
    assert me_r.status_code == 200, me_r.text
    assert me_r.json()["id"] == created["id"]

    # Seller token must be rejected from admin seller endpoints
    admin_attempt = await client.get("/api/v1/admin/sellers", headers=seller_headers)
    assert admin_attempt.status_code in (401, 403), admin_attempt.text

    # Seller must NEVER appear in admin team list or hold owner/platform_admin role
    team_r = await client.get("/api/v1/admin/users?team_only=true&page=1&page_size=100", headers=admin)
    assert team_r.status_code == 200, team_r.text
    team_emails = [u["email"].lower() for u in team_r.json().get("items", [])]
    assert payload1["email"].lower() not in team_emails

    users_search_r = await client.get(f"/api/v1/admin/users?q={payload1['email']}", headers=admin)
    assert users_search_r.status_code == 200, users_search_r.text
    for u in users_search_r.json().get("items", []):
        if u["email"].lower() == payload1["email"].lower():
            assert not any(role in ("owner", "platform_admin", "staff") for role in u.get("roles", []))

    # Even if seller logs in on main /auth/login, they must NOT receive admin/owner privileges
    main_login_r = await client.post(
        "/api/v1/auth/login",
        json={"email": payload1["email"], "password": created["generated_password"]},
    )
    assert main_login_r.status_code == 200, main_login_r.text
    main_token = main_login_r.json()["access_token"]
    main_admin_attempt = await client.get(
        "/api/v1/admin/users",
        headers={"Authorization": f"Bearer {main_token}"},
    )
    assert main_admin_attempt.status_code == 403, main_admin_attempt.text

    # Reusing an existing buyer's email must still succeed cleanly
    existing_buyer = await register_and_login(client, int(uuid.uuid4().hex[:6], 16) % 900000 + 100000)
    tag2 = uuid.uuid4().hex[:6]
    payload2 = _make_seller_payload(tag2, email=existing_buyer["email"], phone=f"97{str(int(tag2, 16))[:8].zfill(8)}")
    r2 = await client.post("/api/v1/admin/sellers", json=payload2, headers=admin)
    assert r2.status_code == 201, r2.text
    created2 = r2.json()
    assert created2["status"] == "ACTIVE"

    login_r2 = await client.post(
        "/api/v1/seller/auth/login",
        json={"email": existing_buyer["email"], "password": created2["generated_password"]},
    )
    assert login_r2.status_code == 200, login_r2.text


async def test_seller_apply_and_admin_approve(client, admin):
    tag = uuid.uuid4().hex[:6]
    num = str(int(tag, 16))[:8].zfill(8)
    email = f"apply.{tag}@example.com"

    apply_r = await client.post(
        "/api/v1/sellers/apply",
        json={
            "name": f"Applicant {tag}",
            "business_name": f"Atelier {tag}",
            "email": email,
            "phone": f"96{num}",
            "city": "Jaipur",
            "state": "Rajasthan",
            "pincode": "302001",
            "address": "MI Road",
        },
    )
    assert apply_r.status_code in (200, 201), apply_r.text
    app_data = apply_r.json()
    seller_id = app_data["id"]

    approve_r = await client.post(
        f"/api/v1/admin/sellers/{seller_id}/approve",
        json={"commission_rate": 8.5},
        headers=admin,
    )
    assert approve_r.status_code == 200, approve_r.text
    approved = approve_r.json()
    assert approved["status"] == "ACTIVE"
    assert approved["generated_password"]

    login_r = await client.post(
        "/api/v1/seller/auth/login",
        json={"email": email, "password": approved["generated_password"]},
    )
    assert login_r.status_code == 200, login_r.text
    assert "platform_admin" not in (login_r.json().get("roles") or [])


async def test_fashion_category_admin_crud_and_seller_subcategory_flow(client, admin):
    # 1. Fashion root category exists and is visible on storefront & seller portal
    store_cats_r = await client.get("/api/v1/store/categories")
    assert store_cats_r.status_code == 200, store_cats_r.text
    store_cats = store_cats_r.json()
    fashion = next((c for c in store_cats if c["slug"] == "fashion" or c["name"].lower() == "fashion"), None)
    assert fashion is not None, f"Fashion category missing from storefront: {store_cats}"

    # 2. Admin creates and updates a main category with icon/keywords/custom slug
    tag = uuid.uuid4().hex[:6]
    cat_create = await client.post(
        "/api/v1/products/categories",
        json={
            "name": f"Lifestyle {tag}",
            "slug": f"lifestyle-{tag}",
            "description": "Lifestyle catalog",
            "icon": "sparkles",
            "keywords": "lifestyle,gift",
            "sort_order": 15,
        },
        headers=admin,
    )
    assert cat_create.status_code == 201, cat_create.text
    created_cat = cat_create.json()
    assert created_cat["slug"] == f"lifestyle-{tag}"
    assert created_cat["icon"] == "sparkles"
    assert created_cat["keywords"] == "lifestyle,gift"

    cat_upd = await client.put(
        f"/api/v1/products/categories/{created_cat['id']}",
        json={"name": f"Lifestyle Plus {tag}", "icon": "shirt", "keywords": "apparel,lifestyle"},
        headers=admin,
    )
    assert cat_upd.status_code == 200, cat_upd.text
    assert cat_upd.json()["name"] == f"Lifestyle Plus {tag}"
    assert cat_upd.json()["icon"] == "shirt"

    bad_parent = await client.post(
        "/api/v1/products/categories",
        json={"name": f"Orphan {tag}", "parent_id": str(uuid.uuid4())},
        headers=admin,
    )
    assert bad_parent.status_code == 404, bad_parent.text

    # 3. Provision a fashion seller and add a Fashion subcategory as that seller
    seller_tag = uuid.uuid4().hex[:6]
    seller_payload = _make_seller_payload(seller_tag)
    seller_res = await client.post(
        "/api/v1/admin/sellers",
        json=seller_payload,
        headers=admin,
    )
    assert seller_res.status_code == 201, seller_res.text
    seller_data = seller_res.json()

    login_r = await client.post(
        "/api/v1/seller/auth/login",
        json={"email": seller_payload["email"], "password": seller_data["generated_password"]},
    )
    assert login_r.status_code == 200, login_r.text
    seller_headers = {"Authorization": f"Bearer {login_r.json()['access_token']}"}

    sub_name = f"Mens Kurtas {seller_tag}"
    suggest_r = await client.post(
        "/api/v1/seller/categories/suggest",
        json={"name": sub_name, "parent_id": fashion["id"]},
        headers=seller_headers,
    )
    assert suggest_r.status_code in (200, 201), suggest_r.text
    sub = suggest_r.json()
    assert sub["status"] == "APPROVED"
    assert sub["parent_id"] == fashion["id"]

    # Subcategory appears immediately under Fashion in /seller/categories and /store/categories
    seller_tree_r = await client.get("/api/v1/seller/categories", headers=seller_headers)
    assert seller_tree_r.status_code == 200, seller_tree_r.text
    fashion_node = next((c for c in seller_tree_r.json() if c["id"] == fashion["id"]), None)
    assert fashion_node is not None
    assert any(ch["id"] == sub["id"] for ch in fashion_node.get("children", []))

    store_cats_after = (await client.get("/api/v1/store/categories")).json()
    fashion_after = next((c for c in store_cats_after if c["id"] == fashion["id"]), None)
    assert fashion_after is not None
    assert any(ch["id"] == sub["id"] for ch in fashion_after.get("children", []))

    # Seller can immediately list a product inside the newly created Fashion subcategory
    prod_r = await client.post(
        "/api/v1/seller/products",
        json={
            "name": f"Cotton Kurta {seller_tag}",
            "brand": "Elektrix Fashion",
            "category_id": sub["id"],
            "price": 1299,
            "mrp": 1999,
            "stock": 12,
        },
        headers=seller_headers,
    )
    assert prod_r.status_code == 201, prod_r.text
    created_prod = prod_r.json()
    assert created_prod["status"] == "created"

    prod_detail_r = await client.get(
        f"/api/v1/seller/products/{created_prod['id']}",
        headers=seller_headers,
    )
    assert prod_detail_r.status_code == 200, prod_detail_r.text
    assert prod_detail_r.json()["category_id"] == sub["id"]
    assert prod_detail_r.json()["category_name"] == sub_name
