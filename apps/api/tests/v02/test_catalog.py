"""Storefront catalog: scoping, filters, search, detail, effective pricing,
categories, related products."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from conftest import get_store_products

pytestmark = pytest.mark.asyncio


async def test_catalog_lists_only_store_products(client):
    data = await get_store_products(client, page_size=50)
    assert data["total"] >= 20
    for item in data["items"]:
        assert item["status"] == "ACTIVE"
        assert item["effective_price"] > 0
        assert item["mrp"] and item["mrp"] >= item["effective_price"]


async def test_category_filter(client):
    data = await get_store_products(client, category="audio")
    assert data["total"] > 0
    assert all(i["category_slug"] in ("wireless-earbuds", "audio") for i in data["items"])


async def test_price_filters_sort_and_search(client):
    data = await get_store_products(client, min_price=100000, max_price=400000, sort="price_asc")
    assert all(100000 <= i["effective_price"] <= 400000 for i in data["items"])
    prices = [i["effective_price"] for i in data["items"]]
    assert prices == sorted(prices)

    sugg = await client.get("/api/v1/store/products/search", params={"q": "earbuds"})
    assert sugg.status_code == 200
    assert any("earbuds" in s["name"].lower() for s in sugg.json())
    assert all(s["effective_price"] > 0 for s in sugg.json())


async def test_product_detail_and_related(client):
    listing = await get_store_products(client)
    slug = listing["items"][0]["slug"]
    r = await client.get(f"/api/v1/store/products/{slug}")
    assert r.status_code == 200
    detail = r.json()
    assert detail["slug"] == slug
    assert detail["stock"] is not None
    assert isinstance(detail["images"], list) and detail["images"]

    r2 = await client.get(f"/api/v1/store/products/{slug}/related")
    assert r2.status_code == 200
    assert isinstance(r2.json(), list)


async def test_effective_price_matches_sql_and_python(client):
    """The SQL catalog expression and the Python pricing helper must agree."""
    from modules.orders.pricing import effective_price
    from sqlalchemy import text
    from core.database import async_session_maker
    from modules.products.repository import ProductRepository

    listing = await get_store_products(client, page_size=50)
    async with async_session_maker() as s:
        repo = ProductRepository(s)
        for item in listing["items"]:
            product = await repo.get_by_id(item["id"])
            assert effective_price(product) == item["effective_price"], item["name"]


async def test_festival_offer_activates_in_window(client, admin):
    """A sale_price inside its window becomes the effective price."""
    listing = await get_store_products(client)
    product = listing["items"][0]
    now = datetime.now(timezone.utc)
    payload = {
        "sale_price": max(product["price"] - 10000, 100),
        "offer_starts_at": (now - timedelta(minutes=1)).isoformat(),
        "offer_ends_at": (now + timedelta(days=5)).isoformat(),
    }
    r = await client.put(f"/api/v1/products/{product['id']}", headers=admin, json=payload)
    assert r.status_code == 200, r.text

    r2 = await client.get(f"/api/v1/store/products/{product['slug']}")
    detail = r2.json()
    assert detail["effective_price"] == payload["sale_price"]
    assert detail["on_offer"] is True
    assert detail["discount_percent"] > 0

    # Cleanup: remove the offer
    await client.put(f"/api/v1/products/{product['id']}", headers=admin, json={
        "sale_price": None, "offer_starts_at": None, "offer_ends_at": None,
    })


async def test_categories_tree(client):
    r = await client.get("/api/v1/store/categories")
    assert r.status_code == 200
    cats = r.json()
    assert len(cats) >= 5
    assert any(c["slug"] == "audio" for c in cats)
    for c in cats:
        if c["slug"] == "audio":
            assert any(ch["slug"] == "wireless-earbuds" for ch in c["children"])


def test_product_media_url_allowlist():
    """Regression: the CDN allowlist on the product-media WRITE path must be
    live (a duplicate ProductMediaCreate once shadowed the validator), while
    the read path stays lenient for rows created before the allowlist."""
    from pydantic import ValidationError
    from modules.products.schemas import ProductMediaCreate, ProductMediaResponse

    for bad in (
        "https://images.unsplash.com/photo-1.jpg",
        "javascript:alert(1)",
        "http://media.elektrix.in/a.jpg",
        "https://evil.example.com/a.jpg",
    ):
        try:
            ProductMediaCreate(media_url=bad)
            raise AssertionError(f"expected rejection for {bad}")
        except ValidationError:
            pass

    ProductMediaCreate(media_url="https://media.elektrix.in/products/a.jpg")
    ProductMediaCreate(media_url="https://pub-abc123.r2.dev/x.png")
    # Legacy rows keep serializing on the read path
    ProductMediaResponse(id="1", product_id="p", media_url="https://images.unsplash.com/legacy.jpg")


async def test_seller_price_and_mrp_syncs_listing_and_storefront(client):
    """Seller price/MRP updates (including >= ₹5,000 products and non-author
    offers) must update seller_listings AND products AND surface immediately
    across seller portal and storefront endpoints."""
    import uuid
    from sqlalchemy import text
    from core.database import async_session_maker
    from modules.sellers.schemas import SellerAttachOffer, SellerProductCreate, SellerProductUpdate
    from modules.sellers.service import SellerService
    from modules.storefront.catalog import CatalogService

    suffix = uuid.uuid4().hex[:6]
    s1_id = str(uuid.uuid4())
    s2_id = str(uuid.uuid4())

    async with async_session_maker() as s:
        for sid, label in ((s1_id, "Alpha"), (s2_id, "Beta")):
            await s.execute(text("""
                INSERT INTO sellers (id, name, business_name, email, status)
                VALUES (:id, :name, :bname, :email, 'ACTIVE')
            """), {
                "id": sid,
                "name": f"{label} Owner",
                "bname": f"{label} Electronics",
                "email": f"{label.lower()}.{suffix}@vendor.in",
            })
        await s.commit()

        svc = SellerService(s)
        created = await svc.create_seller_product(s1_id, SellerProductCreate(
            name=f"SyncTest Phone {suffix}",
            brand="Vivo",
            price=62999,
            mrp=89999,
            stock=10,
            sku=f"SYNC-{suffix.upper()}",
        ))
        pid = created["id"]
        slug = created["slug"]

        # Author updates price & MRP -> updates both seller_listings and products
        await svc.update_seller_product(s1_id, pid, SellerProductUpdate(
            price=59999,
            mrp=99999,
            stock=12,
        ))
        detail = await svc.get_seller_product(s1_id, pid)
        assert detail["price"] == 5999900
        assert detail["mrp"] == 9999900

        # Non-author attaches lower offer, then changes both price & MRP
        await svc.attach_seller_offer(s2_id, SellerAttachOffer(
            product_id=pid,
            price=54999,
            mrp=99999,
            stock=5,
        ))
        await svc.update_seller_product(s2_id, pid, SellerProductUpdate(
            price=51999,
            mrp=94999,
            stock=7,
        ))
        s2_detail = await svc.get_seller_product(s2_id, pid)
        assert s2_detail["price"] == 5199900
        assert s2_detail["mrp"] == 9499900

        # Storefront get_products_by_ids (used by homepage catalogues) reflects winning offer
        from core.store import get_store_business_id
        bid = await get_store_business_id(s)
        await s.execute(text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(bid)})
        by_ids = await CatalogService(s).get_products_by_ids([pid])
        assert len(by_ids) == 1
        assert by_ids[0]["price"] == 5199900
        assert by_ids[0]["mrp"] == 9499900

    # Storefront public HTTP endpoint reflects winning offer immediately
    r = await client.get(f"/api/v1/store/products/{slug}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["price"] == 5199900
    assert body["mrp"] == 9499900
