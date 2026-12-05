#!/usr/bin/env python3
"""Safe test-data cleaner for ELEKTRIX Postgres databases.

Targets strictly synthetic test rows (`@example.com`, `@deleted.elektrix.invalid`,
and `Smoke Test` users with zero staff/seller roles) while leaving all real
customers, real orders, catalog rows, and admin accounts untouched.

Usage:
  python scripts/cleanup_test_data.py            # dry-run (default, prints counts only)
  python scripts/cleanup_test_data.py --apply      # deletes matched test rows in a transaction
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from dotenv import dotenv_values
import psycopg2


def _resolve_dsn() -> str:
    dsn = os.environ.get("SYNC_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
    if not dsn:
        env_path = Path(__file__).resolve().parents[1] / ".env"
        if env_path.exists():
            vals = dotenv_values(env_path)
            dsn = vals.get("SYNC_DATABASE_URL") or vals.get("DATABASE_URL", "")
    return dsn.replace("+asyncpg", "")


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean synthetic @example.com / Smoke Test DB rows.")
    parser.add_argument("--apply", action="store_true", help="Commit deletions (default is dry-run).")
    args = parser.parse_args()

    dsn = _resolve_dsn()
    if not dsn:
        raise SystemExit("SYNC_DATABASE_URL or DATABASE_URL is required")

    conn = psycopg2.connect(dsn)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT u.id, u.email
            FROM users u
            WHERE (
                u.email ILIKE '%@example.com'
                OR u.email ILIKE '%@deleted.elektrix.invalid'
                OR (u.first_name = 'Smoke' AND u.last_name = 'Test')
            )
            AND NOT EXISTS (SELECT 1 FROM business_members bm WHERE bm.user_id = u.id)
            AND NOT EXISTS (SELECT 1 FROM sellers s WHERE lower(s.email) = lower(u.email))
        """)
        user_rows = cur.fetchall()
        user_ids = [r[0] for r in user_rows]

        order_ids: list[str] = []
        payment_ids: list[str] = []
        cart_ids: list[str] = []
        if user_ids:
            cur.execute("SELECT id FROM orders WHERE user_id = ANY(%s)", (user_ids,))
            order_ids = [r[0] for r in cur.fetchall()]
            cur.execute("SELECT id FROM payments WHERE user_id = ANY(%s) OR order_id = ANY(%s)", (user_ids, order_ids or [""]))
            payment_ids = [r[0] for r in cur.fetchall()]
            cur.execute("SELECT id FROM carts WHERE user_id = ANY(%s)", (user_ids,))
            cart_ids = [r[0] for r in cur.fetchall()]

        cur.execute("SELECT count(*) FROM customers WHERE email ILIKE '%@example.com' OR lower(name) = 'smoke test'")
        cust_count = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM newsletter_subscribers WHERE email ILIKE '%@example.com'")
        news_count = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM outbox_events WHERE payload::text ILIKE '%@example.com%'")
        outbox_count = cur.fetchone()[0]

        print(f"Matched test users: {len(user_ids)}")
        print(f"Matched test orders: {len(order_ids)}")
        print(f"Matched test payments: {len(payment_ids)}")
        print(f"Matched test carts: {len(cart_ids)}")
        print(f"Matched test customers: {cust_count}")
        print(f"Matched test newsletter rows: {news_count}")
        print(f"Matched test outbox events: {outbox_count}")

        if not args.apply:
            print("Dry-run only. Pass --apply to delete these test rows.")
            conn.rollback()
            return 0

        if payment_ids:
            cur.execute("DELETE FROM return_requests WHERE payment_id = ANY(%s)", (payment_ids,))
            cur.execute("DELETE FROM payment_events WHERE payment_id = ANY(%s)", (payment_ids,))
            cur.execute("DELETE FROM payments WHERE id = ANY(%s)", (payment_ids,))
        if order_ids:
            cur.execute("DELETE FROM return_requests WHERE order_id = ANY(%s)", (order_ids,))
            cur.execute("DELETE FROM order_notes WHERE order_id = ANY(%s)", (order_ids,))
            cur.execute("DELETE FROM order_items WHERE order_id = ANY(%s)", (order_ids,))
            cur.execute("DELETE FROM coupon_usages WHERE order_id = ANY(%s)", (order_ids,))
            cur.execute("DELETE FROM orders WHERE id = ANY(%s)", (order_ids,))
        if cart_ids:
            cur.execute("DELETE FROM cart_items WHERE cart_id = ANY(%s)", (cart_ids,))
            cur.execute("DELETE FROM carts WHERE id = ANY(%s)", (cart_ids,))
        if user_ids:
            cur.execute("SELECT to_regclass('public.cancelled_orders')")
            if cur.fetchone()[0]:
                cur.execute(
                    "DELETE FROM cancelled_orders WHERE user_id = ANY(%s) OR id = ANY(%s)",
                    (user_ids, order_ids or [""]),
                )
            cur.execute("DELETE FROM support_ticket_messages WHERE ticket_id IN (SELECT id FROM support_tickets WHERE user_id = ANY(%s))", (user_ids,))
            cur.execute("DELETE FROM support_tickets WHERE user_id = ANY(%s)", (user_ids,))
            cur.execute("DELETE FROM return_requests WHERE user_id = ANY(%s)", (user_ids,))
            cur.execute("DELETE FROM order_notes WHERE author_id = ANY(%s)", (user_ids,))
            cur.execute("DELETE FROM product_reviews WHERE user_id = ANY(%s)", (user_ids,))
            cur.execute("DELETE FROM audit_logs WHERE actor_id = ANY(%s)", (user_ids,))
            cur.execute("DELETE FROM notifications WHERE user_id = ANY(%s)", (user_ids,))
            cur.execute("DELETE FROM wishlist_items WHERE user_id = ANY(%s)", (user_ids,))
            cur.execute("DELETE FROM stock_alerts WHERE user_id = ANY(%s)", (user_ids,))
            cur.execute("DELETE FROM addresses WHERE user_id = ANY(%s)", (user_ids,))
            cur.execute("DELETE FROM coupon_usages WHERE user_id = ANY(%s)", (user_ids,))
            cur.execute("DELETE FROM users WHERE id = ANY(%s)", (user_ids,))

        cur.execute("DELETE FROM customers WHERE email ILIKE '%@example.com' OR lower(name) = 'smoke test'")
        cur.execute("DELETE FROM newsletter_subscribers WHERE email ILIKE '%@example.com'")
        cur.execute("DELETE FROM outbox_events WHERE payload::text ILIKE '%@example.com%'")
        conn.commit()
        print("Cleanup committed successfully.")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
