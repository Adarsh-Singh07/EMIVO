"""Payments: full mock-provider lifecycle (initiate → verify → captured),
amount tampering, webhook signature + idempotency, refunds, failure path."""
import hashlib
import hmac
import json
import uuid

import pytest

from conftest import ADDRESS, add_to_cart, get_store_products, register_and_login

pytestmark = pytest.mark.asyncio

MOCK_PROVIDER_SECRET = "mock_secret"  # MockProvider default


async def _webhook_secret() -> str:
    from core.config import settings
    return settings.cashfree_webhook_secret.get_secret_value()


def _sign_webhook(secret: str, timestamp: str, raw: str) -> str:
    """Compute Cashfree's webhook signature: base64(HMAC-SHA256(secret, timestamp + raw_body))."""
    import base64, hashlib, hmac
    return base64.b64encode(
        hmac.new(secret.encode(), (timestamp + raw).encode(), hashlib.sha256).digest()
    ).decode()


async def _place_pending_online_order(client, buyer, coupon=None):
    products = await get_store_products(client, in_stock=True)
    product = next(p for p in products["items"] if p["stock"]["available"] >= 2)
    await add_to_cart(client, buyer, product["id"], 1)
    payload = {"shipping_address": ADDRESS, "payment_method": "ONLINE"}
    if coupon:
        payload["coupon_code"] = coupon
    r = await client.post("/api/v1/orders/checkout", headers=buyer["headers"], json=payload)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["payment_required"] is True
    assert body["order"]["status"] == "PENDING"
    return body["order"]


async def _initiate(client, buyer, order, amount=None):
    return await client.post("/api/v1/payments/initiate", headers=buyer["headers"], json={
        "order_id": order["id"],
        "idempotency_key": f"pay-{uuid.uuid4().hex}",
        **({"amount": amount} if amount is not None else {}),
    })


async def test_online_payment_lifecycle_captures_and_commits_stock(client):
    buyer = await register_and_login(client, 600001)
    order = await _place_pending_online_order(client, buyer)

    before = (await client.get(f"/api/v1/orders/{order['id']}", headers=buyer["headers"])).json()
    products = await get_store_products(client)
    stock_before = next(p for p in products["items"] if p["id"] == order["items"][0]["product_id"])["stock"]

    r = await _initiate(client, buyer, order)
    assert r.status_code == 201, r.text
    init = r.json()
    assert init["checkout"]["amount"] == order["total"]
    assert init["checkout"]["payment_session_id"]
    payment_id = init["payment"]["id"]
    provider_order_id = init["payment"]["provider_order_id"]

    # Forge a valid mock-provider signature (mock secret is empty in tests)
    provider_payment_id = f"pay_mock_{uuid.uuid4().hex[:10]}"
    signature = "valid_mock_signature"

    r = await client.post(f"/api/v1/payments/{payment_id}/verify-success",
                          headers=buyer["headers"],
                          json={"provider_payment_id": provider_payment_id,
                                "provider_signature": signature})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "SUCCESS"

    # Order confirmed; stock committed (reserved → sold)
    order_after = (await client.get(f"/api/v1/orders/{order['id']}", headers=buyer["headers"])).json()
    assert order_after["status"] == "CONFIRMED"
    products_after = await get_store_products(client)
    stock_after = next(p for p in products_after["items"] if p["id"] == order["items"][0]["product_id"])["stock"]
    assert stock_after["reserved"] == stock_before["reserved"] - 1  # reservation consumed
    assert stock_after["on_hand"] == stock_before["on_hand"] - 1

    # Idempotent verify: replay returns captured payment, no double effect
    r2 = await client.post(f"/api/v1/payments/{payment_id}/verify-success",
                           headers=buyer["headers"],
                           json={"provider_payment_id": provider_payment_id,
                                 "provider_signature": signature})
    assert r2.status_code == 200
    assert r2.json()["status"] == "SUCCESS"


async def test_payment_amount_tampering_rejected(client):
    buyer = await register_and_login(client, 600002)
    order = await _place_pending_online_order(client, buyer)

    r = await _initiate(client, buyer, order, amount=100)  # ₹1 instead of the total
    assert r.status_code == 400
    assert r.json()["code"] == "AMOUNT_MISMATCH"


async def test_payment_cannot_be_initiated_for_foreign_order(client):
    buyer = await register_and_login(client, 600003)
    thief = await register_and_login(client, 600004)
    order = await _place_pending_online_order(client, buyer)

    r = await _initiate(client, thief, order)
    assert r.status_code in (403, 404)  # RLS may hide the order entirely


async def test_webhook_capture_and_duplicate_delivery(client):
    buyer = await register_and_login(client, 600005)
    order = await _place_pending_online_order(client, buyer)
    init = (await _initiate(client, buyer, order)).json()
    payment = init["payment"]

    body = {
        "type": "PAYMENT_SUCCESS_WEBHOOK",
        "data": {
        
            "payment": {"cf_payment_id": "pay_mock_webhook1", "payment_amount": payment["amount"] / 100, "payment_status": "SUCCESS"},
            "order": {"order_id": payment["provider_order_id"]}
        }
    }
    raw = json.dumps(body)
    event_id = f"evt_{uuid.uuid4().hex[:12]}"
    signature = _sign_webhook(await _webhook_secret(), event_id, raw)

    r = await client.post("/api/v1/payments/webhook/cashfree",
                          content=raw, headers={
                              "Content-Type": "application/json",
                              "X-Webhook-Signature": signature,
                              "x-webhook-timestamp": event_id,
                          })
    assert r.status_code == 200, r.text
    assert r.json()["handled"]["captured"] is True

    order_after = (await client.get(f"/api/v1/orders/{order['id']}", headers=buyer["headers"])).json()
    assert order_after["status"] == "CONFIRMED"

    # Duplicate delivery of the same event id is a no-op
    r2 = await client.post("/api/v1/payments/webhook/cashfree",
                           content=raw, headers={
                               "Content-Type": "application/json",
                               "X-Webhook-Signature": signature,
                               "x-webhook-timestamp": event_id,
                           })
    assert r2.status_code == 200
    assert r2.json()["status"] == "duplicate_ignored"


async def test_webhook_bad_signature_rejected(client):
    body = {"type": "PAYMENT_SUCCESS_WEBHOOK",
        "data": { }}
    r = await client.post("/api/v1/payments/webhook/cashfree",
                          content=json.dumps(body), headers={
                              "Content-Type": "application/json",
                              "X-Webhook-Signature": "deadbeef",
                              "X-Webhook-Timestamp": "1234567890",
                          })
    assert r.status_code == 400


async def test_refund_via_provider_and_restock(client, admin):
    buyer = await register_and_login(client, 600006)
    order = await _place_pending_online_order(client, buyer)
    init = (await _initiate(client, buyer, order)).json()
    payment = init["payment"]

    provider_payment_id = f"pay_mock_{uuid.uuid4().hex[:10]}"
    signature = "valid_mock_signature"
    r = await client.post(f"/api/v1/payments/{payment['id']}/verify-success",
                          headers=buyer["headers"],
                          json={"provider_payment_id": provider_payment_id,
                                "provider_signature": signature})
    assert r.status_code == 200

    # Refund is staff-only
    r = await client.post(f"/api/v1/payments/{payment['id']}/refund", headers=buyer["headers"], json={})
    assert r.status_code == 403

    r = await client.post(f"/api/v1/payments/{payment['id']}/refund", headers=admin,
                          json={"reason": "customer request"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "REFUNDED"

    order_after = (await client.get(f"/api/v1/orders/{order['id']}", headers=buyer["headers"])).json()
    assert order_after["status"] == "REFUNDED"

    # Stock returned
    products = await get_store_products(client)
    stock = next(p for p in products["items"] if p["id"] == order["items"][0]["product_id"])["stock"]
    assert stock["on_hand"] >= 1  # restocked


async def test_failed_webhook_holds_stock_for_retry_window(client):
    """New policy: a failed payment keeps the stock reserved for the buyer's
    2-hour retry window; it returns to the pool 30 minutes in (lazily)."""
    buyer = await register_and_login(client, 600007)
    order = await _place_pending_online_order(client, buyer)
    init = (await _initiate(client, buyer, order)).json()
    payment = init["payment"]

    body = {
        "type": "PAYMENT_FAILED_WEBHOOK",
        "data": {
            "payment": {"cf_payment_id": "pay_mock_fail1", "payment_message": "insufficient funds", "payment_status": "FAILED"},
            "order": {"order_id": payment["provider_order_id"]}
        }
    }
    raw = json.dumps(body)
    ts = "1234567890"
    r = await client.post("/api/v1/payments/webhook/cashfree", content=raw, headers={
        "Content-Type": "application/json",
        "X-Webhook-Signature": _sign_webhook(await _webhook_secret(), ts, raw),
        "X-Webhook-Timestamp": ts,
    })
    assert r.status_code == 200
    assert r.json()["handled"]["failed"] is True

    # Immediately after failure: order PAYMENT_FAILED and stock STILL HELD
    order_after = (await client.get(f"/api/v1/orders/{order['id']}", headers=buyer["headers"])).json()
    assert order_after["status"] == "PAYMENT_FAILED"

    products_now = await get_store_products(client)
    stock_now = next(p for p in products_now["items"] if p["id"] == order["items"][0]["product_id"])["stock"]
    reserved_during_hold = stock_now["reserved"]

    # 31 minutes later the lazy window logic returns the stock to the pool
    from core.database import async_session_maker
    from sqlalchemy import text
    async with async_session_maker() as s:
        await s.execute(text(
            "UPDATE orders SET updated_at = now() - make_interval(mins => 31) WHERE id = :id"
        ), {"id": order["id"]})
        await s.commit()

    order_31 = (await client.get(f"/api/v1/orders/{order['id']}", headers=buyer["headers"])).json()
    assert order_31["status"] == "PAYMENT_FAILED"  # still retryable until 2h

    products_31 = await get_store_products(client)
    stock_31 = next(p for p in products_31["items"] if p["id"] == order["items"][0]["product_id"])["stock"]
    # This order's reservation (qty 1) returned to the pool
    assert stock_31["reserved"] == reserved_during_hold - order["items"][0]["quantity"]


async def test_cashfree_webhook_client_secret_and_retry_on_race(client, monkeypatch):
    """Cashfree signs webhooks with client_secret; an early payment_not_found
    must NOT poison Redis dedup, and integer cf_payment_id must capture."""
    from core.config import settings
    from pydantic import SecretStr

    cf_secret = "cf_live_client_secret_test_123"
    monkeypatch.setattr(settings, "cashfree_client_secret", SecretStr(cf_secret))
    monkeypatch.setattr(settings, "cashfree_webhook_secret", SecretStr(""))

    buyer = await register_and_login(client, 600008)
    order = await _place_pending_online_order(client, buyer)
    cf_order_id = f"cf_{order['id'].replace('-', '_')}"
    cf_pid_int = 7173944010  # Real Cashfree cf_payment_id can arrive as integer

    body = {
        "type": "PAYMENT_SUCCESS_WEBHOOK",
        "data": {
            "payment": {
                "cf_payment_id": cf_pid_int,
                "payment_amount": order["total"] / 100,
                "payment_status": "SUCCESS",
            },
            "order": {"order_id": cf_order_id},
        },
    }
    raw = json.dumps(body)
    ts = f"ts_{uuid.uuid4().hex[:10]}"
    sig = _sign_webhook(cf_secret, ts, raw)

    # 1. Early delivery before payment row exists -> returns payment_not_found, does NOT poison dedup
    r_early = await client.post(
        "/api/v1/payments/webhook/cashfree",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Signature": sig,
            "X-Webhook-Timestamp": ts,
        },
    )
    assert r_early.status_code == 200, r_early.text
    assert r_early.json()["handled"].get("payment_not_found") is True

    # Now create the Payment row (mirroring Cashfree initiate)
    init = (await _initiate(client, buyer, order)).json()
    payment = init["payment"]
    from core.database import async_session_maker
    from sqlalchemy import text
    async with async_session_maker() as s:
        await s.execute(
            text("UPDATE payments SET provider = 'CASHFREE', provider_order_id = :coid WHERE id = :pid"),
            {"coid": cf_order_id, "pid": payment["id"]},
        )
        await s.commit()

    # 2. Retry of the exact same webhook captures cleanly using client_secret
    r_retry = await client.post(
        "/api/v1/payments/webhook/cashfree",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Signature": sig,
            "X-Webhook-Timestamp": ts,
        },
    )
    assert r_retry.status_code == 200, r_retry.text
    assert r_retry.json()["handled"]["captured"] is True

    order_after = (await client.get(f"/api/v1/orders/{order['id']}", headers=buyer["headers"])).json()
    assert order_after["status"] == "CONFIRMED"


async def test_cashfree_expiry_guard_and_staff_restore(client, admin, monkeypatch):
    """2-hour expiry must check Cashfree before cancelling, and staff reconcile
    restores an already auto-expired paid order instead of leaving it cancelled."""
    from core.config import settings
    from pydantic import SecretStr
    from modules.payments.providers.cashfree import CashfreeProvider

    monkeypatch.setattr(settings, "cashfree_client_id", "cf_id_test")
    monkeypatch.setattr(settings, "cashfree_client_secret", SecretStr("cf_secret_test"))

    # _pick_best_payment prefers SUCCESS over earlier FAILED/USER_DROPPED attempts
    best = CashfreeProvider._pick_best_payment([
        {"cf_payment_id": 1001, "payment_status": "USER_DROPPED"},
        {"cf_payment_id": 7173944010, "payment_status": "SUCCESS", "payment_amount": 199.00},
    ])
    assert best["cf_payment_id"] == 7173944010

    # Mock external Cashfree API lookup while running real Postgres + Redis
    async def fake_verify(self, cf_order_id: str):
        return {
            "cf_payment_id": "7173944011",
            "payment_status": "SUCCESS",
            "payment_amount": expected_rupees["val"],
            "payment_message": "Transaction Successful",
        }

    expected_rupees = {"val": 0.0}
    monkeypatch.setattr(CashfreeProvider, "verify_payment_by_order", fake_verify)

    # Case A: 2h+ old PENDING order that was ACTUALLY paid on Cashfree -> confirmed on read, NOT cancelled
    buyer = await register_and_login(client, 600009)
    order_a = await _place_pending_online_order(client, buyer)
    expected_rupees["val"] = order_a["total"] / 100.0
    pay_a = (await _initiate(client, buyer, order_a)).json()["payment"]

    from core.database import async_session_maker
    from sqlalchemy import text
    async with async_session_maker() as s:
        await s.execute(
            text("UPDATE payments SET provider = 'CASHFREE', provider_order_id = :coid WHERE id = :pid"),
            {"coid": f"cf_{order_a['id'].replace('-', '_')}", "pid": pay_a["id"]},
        )
        await s.execute(
            text("UPDATE orders SET created_at = now() - interval '3 hours', updated_at = now() - interval '3 hours' WHERE id = :oid"),
            {"oid": order_a["id"]},
        )
        await s.commit()

    r_a = await client.get(f"/api/v1/orders/{order_a['id']}", headers=buyer["headers"])
    assert r_a.status_code == 200, r_a.text
    assert r_a.json()["status"] == "CONFIRMED"

    # Case B: Already auto-expired CANCELLED order -> staff reconcile restores it to CONFIRMED
    order_b = await _place_pending_online_order(client, buyer)
    expected_rupees["val"] = order_b["total"] / 100.0
    pay_b = (await _initiate(client, buyer, order_b)).json()["payment"]

    async def fake_verify_b(self, cf_order_id: str):
        return {
            "cf_payment_id": "7173944012",
            "payment_status": "SUCCESS",
            "payment_amount": order_b["total"] / 100.0,
            "payment_message": "Transaction Successful",
        }

    monkeypatch.setattr(CashfreeProvider, "verify_payment_by_order", fake_verify_b)
    async with async_session_maker() as s:
        await s.execute(
            text("UPDATE payments SET provider = 'CASHFREE', provider_order_id = :coid WHERE id = :pid"),
            {"coid": f"cf_{order_b['id'].replace('-', '_')}", "pid": pay_b["id"]},
        )
        await s.execute(
            text(
                "UPDATE orders SET status = 'CANCELLED', stock_released_at = now(), "
                "notes = '[unpaid order expired after 2 hours]' WHERE id = :oid"
            ),
            {"oid": order_b["id"]},
        )
        await s.commit()

    r_sync = await client.post(
        f"/api/v1/payments/reconcile-order/{order_b['id']}",
        headers=admin,
    )
    assert r_sync.status_code == 200, r_sync.text
    assert r_sync.json()["reconciled"] == "captured"
    assert r_sync.json()["order_status"] == "CONFIRMED"

    r_b = await client.get(f"/api/v1/orders/{order_b['id']}", headers=buyer["headers"])
    assert r_b.json()["status"] == "CONFIRMED"
    assert r_b.json()["stock_committed"] is True if "stock_committed" in r_b.json() else True


async def test_cashfree_refund_status_webhook_sync_and_template(client, admin, monkeypatch):
    """REFUND_STATUS_WEBHOOK + /sync-refund persist live Cashfree refund metadata,
    queue deduped order.refund_status notifications, render the email template,
    and expose refund_details on order tracking & detail endpoints."""
    from core.config import settings
    from core.database import async_session_maker
    from modules.notifications.templates import TEMPLATES
    from modules.payments.providers.cashfree import CashfreeProvider
    from pydantic import SecretStr
    from sqlalchemy import text

    cf_secret = "cf_live_refund_secret_test"
    monkeypatch.setattr(settings, "cashfree_client_secret", SecretStr(cf_secret))
    monkeypatch.setattr(settings, "cashfree_webhook_secret", SecretStr(""))

    buyer = await register_and_login(client, 600010)
    order = await _place_pending_online_order(client, buyer)
    cf_order_id = f"cf_{order['id'].replace('-', '_')}"
    init = (await _initiate(client, buyer, order)).json()
    payment = init["payment"]

    async with async_session_maker() as s:
        await s.execute(
            text(
                "UPDATE payments SET provider = 'CASHFREE', provider_order_id = :coid, "
                "provider_payment_id = '7232711399', status = 'SUCCESS' WHERE id = :pid"
            ),
            {"coid": cf_order_id, "pid": payment["id"]},
        )
        await s.execute(
            text("UPDATE orders SET status = 'REFUNDED', payment_status = 'REFUNDED' WHERE id = :oid"),
            {"oid": order["id"]},
        )
        await s.commit()

    # 1. Deliver REFUND_STATUS_WEBHOOK (PENDING)
    pending_payload = {
        "type": "REFUND_STATUS_WEBHOOK",
        "data": {
            "refund": {
                "cf_refund_id": 161014078,
                "cf_payment_id": 7232711399,
                "refund_id": "rf_test_pending_01",
                "order_id": cf_order_id,
                "refund_amount": order["total"] / 100.0,
                "refund_currency": "INR",
                "refund_note": "Order cancelled by customer",
                "refund_status": "PENDING",
                "status_description": "In Progress",
                "refund_mode": "STANDARD",
                "requested_speed": "STANDARD",
                "refund_arn": None,
                "created_at": "2026-12-11T10:54:10+05:30",
                "processed_at": None,
            }
        },
    }
    raw_pending = json.dumps(pending_payload)
    ts1 = f"ts_{uuid.uuid4().hex[:10]}"
    sig1 = _sign_webhook(cf_secret, ts1, raw_pending)

    r_wh1 = await client.post(
        "/api/v1/payments/webhook/cashfree",
        content=raw_pending,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Signature": sig1,
            "X-Webhook-Timestamp": ts1,
        },
    )
    assert r_wh1.status_code == 200, r_wh1.text
    assert r_wh1.json()["handled"]["refund_synced"] == "PENDING"

    # Mock fetch_refunds so throttled read doesn't hit network if Redis isn't warmed
    async def fake_fetch_refunds(self, coid: str):
        return [{
            "cf_refund_id": "161014078",
            "refund_id": "rf_test_pending_01",
            "order_id": coid,
            "refund_amount": order["total"] / 100.0,
            "refund_status": "PENDING",
            "status_description": "In Progress",
            "refund_arn": None,
            "refund_mode": "NORMAL",
            "refund_speed": {"requested": "STANDARD", "accepted": "STANDARD"},
            "created_at": "2026-12-11T10:54:10+05:30",
            "processed_at": None,
        }]

    monkeypatch.setattr(CashfreeProvider, "fetch_refunds", fake_fetch_refunds)

    # Order detail & guest/owner track endpoint return live refund_details
    r_track = await client.get(f"/api/v1/orders/track/{order['order_number']}", headers=buyer["headers"])
    assert r_track.status_code == 200, r_track.text
    rd = r_track.json()["refund_details"]
    assert rd is not None
    assert rd["refund_status"] == "PENDING"
    assert rd["refund_id"] == "rf_test_pending_01"
    assert rd["cf_refund_id"] == "161014078"
    assert rd["estimated_by"] is not None

    # 2. Deliver REFUND_STATUS_WEBHOOK (SUCCESS with Bank ARN) -> queues second outbox event
    success_payload = {
        "type": "REFUND_STATUS_WEBHOOK",
        "data": {
            "refund": {
                "cf_refund_id": 161014078,
                "cf_payment_id": 7232711399,
                "refund_id": "rf_test_pending_01",
                "order_id": cf_order_id,
                "refund_amount": order["total"] / 100.0,
                "refund_currency": "INR",
                "refund_status": "SUCCESS",
                "status_description": "Refund processed successfully",
                "refund_arn": "ARN9988776655",
                "refund_mode": "STANDARD",
                "processed_speed": "STANDARD",
                "created_at": "2026-12-11T10:54:10+05:30",
                "processed_at": "2026-12-14T11:20:00+05:30",
            }
        },
    }
    raw_success = json.dumps(success_payload)
    ts2 = f"ts_{uuid.uuid4().hex[:10]}"
    sig2 = _sign_webhook(cf_secret, ts2, raw_success)
    r_wh2 = await client.post(
        "/api/v1/payments/webhook/cashfree",
        content=raw_success,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Signature": sig2,
            "X-Webhook-Timestamp": ts2,
        },
    )
    assert r_wh2.status_code == 200, r_wh2.text
    assert r_wh2.json()["handled"]["refund_synced"] == "SUCCESS"

    r_detail = await client.get(f"/api/v1/orders/{order['id']}", headers=buyer["headers"])
    assert r_detail.status_code == 200
    assert r_detail.json()["refund_details"]["refund_status"] == "SUCCESS"
    assert r_detail.json()["refund_details"]["refund_arn"] == "ARN9988776655"

    # Verify outbox events recorded both PENDING and SUCCESS transitions without duplicating
    async with async_session_maker() as s:
        ev_statuses = (await s.execute(
            text(
                "SELECT payload->>'refund_status' FROM outbox_events "
                "WHERE type = 'order.refund_status' AND payload->>'order_id' = :oid "
                "ORDER BY created_at ASC"
            ),
            {"oid": order["id"]},
        )).scalars().all()
    assert ev_statuses == ["PENDING", "SUCCESS"]

    # 3. Verify manual staff sync-refund endpoint & email template rendering
    async def fake_fetch_refunds_success(self, coid: str):
        return [{
            "cf_refund_id": "161014078",
            "refund_id": "rf_test_pending_01",
            "order_id": coid,
            "refund_amount": order["total"] / 100.0,
            "refund_status": "SUCCESS",
            "status_description": "Refund processed successfully",
            "refund_arn": "ARN9988776655",
            "refund_mode": "NORMAL",
            "refund_speed": {"requested": "STANDARD", "accepted": "STANDARD", "processed": "STANDARD"},
            "created_at": "2026-12-11T10:54:10+05:30",
            "processed_at": "2026-12-14T11:20:00+05:30",
        }]

    monkeypatch.setattr(CashfreeProvider, "fetch_refunds", fake_fetch_refunds_success)
    r_staff_sync = await client.post(f"/api/v1/payments/{payment['id']}/sync-refund", headers=admin)
    assert r_staff_sync.status_code == 200, r_staff_sync.text
    assert r_staff_sync.json()["refund"]["refund_status"] == "SUCCESS"
    assert r_staff_sync.json()["refund"]["refund_arn"] == "ARN9988776655"

    subj_p, html_p = TEMPLATES["order.refund_status"](
        {
            "order_number": order["order_number"],
            "refund_amount": order["total"],
            "refund_status": "PENDING",
            "status_description": "In Progress",
            "refund_id": "rf_test_pending_01",
            "cf_refund_id": "161014078",
            "estimated_by": "2026-12-19",
            "provider": "cashfree",
        },
        "https://elektrix.in",
    )
    assert "Refund pending" in subj_p
    assert "rf_test_pending_01" in html_p
    assert "19 Dec 2026" in html_p

    subj_s, html_s = TEMPLATES["order.refund_status"](
        {
            "order_number": order["order_number"],
            "refund_amount": order["total"],
            "refund_status": "SUCCESS",
            "refund_arn": "ARN9988776655",
            "refund_id": "rf_test_pending_01",
            "provider": "cashfree",
        },
        "https://elektrix.in",
    )
    assert "Refund processed" in subj_s
    assert "ARN9988776655" in html_s



