"""backfill real customer names on phone-OTP accounts

Revision ID: 20261205_1000
Revises: 20261128_1000
Create Date: 2026-12-05 10:00:00

Phone-OTP auto-provisioned accounts initially stored placeholder
`first_name = 'Customer'` on `public.users` and `name = 'Customer'` on
`public.customers` even after the buyer saved a delivery address or placed
an order with their real `full_name`.

This idempotent migration backfills placeholder `users.first_name` /
`last_name` (and synced `customers.name`) from each user's default/latest
saved address `full_name` or latest order `shipping_address->>'full_name'`.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20261205_1000"
down_revision: Union[str, None] = "20261128_1000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # 1) Backfill users.first_name / users.last_name where placeholder/blank
    conn.execute(sa.text("""
        WITH resolved AS (
            SELECT
                u.id AS user_id,
                u.email AS user_email,
                COALESCE(
                    (
                        SELECT NULLIF(btrim(a.full_name), '')
                        FROM public.addresses a
                        WHERE a.user_id = u.id
                          AND lower(btrim(a.full_name)) NOT IN ('', 'customer', 'guest')
                        ORDER BY a.is_default DESC, a.created_at DESC
                        LIMIT 1
                    ),
                    (
                        SELECT NULLIF(btrim(o.shipping_address->>'full_name'), '')
                        FROM public.orders o
                        WHERE o.user_id = u.id
                          AND o.deleted_at IS NULL
                          AND lower(COALESCE(btrim(o.shipping_address->>'full_name'), '')) NOT IN ('', 'customer', 'guest')
                        ORDER BY o.created_at DESC
                        LIMIT 1
                    )
                ) AS real_name
            FROM public.users u
            WHERE u.deleted_at IS NULL
              AND lower(COALESCE(btrim(u.first_name), '')) IN ('', 'customer', 'guest')
              AND COALESCE(btrim(u.last_name), '') = ''
        ),
        normalized AS (
            SELECT
                user_id,
                user_email,
                regexp_replace(btrim(real_name), '\\s+', ' ', 'g') AS clean_name
            FROM resolved
            WHERE real_name IS NOT NULL
        )
        UPDATE public.users u
        SET
            first_name = left(split_part(n.clean_name, ' ', 1), 100),
            last_name = CASE
                WHEN position(' ' in n.clean_name) > 0
                THEN left(btrim(substring(n.clean_name from position(' ' in n.clean_name) + 1)), 100)
                ELSE ''
            END,
            updated_at = now()
        FROM normalized n
        WHERE u.id = n.user_id
    """))

    # 2) Sync CRM customers.name wherever customers.name is still placeholder/blank
    conn.execute(sa.text("""
        UPDATE public.customers c
        SET
            name = btrim(u.first_name || CASE WHEN COALESCE(btrim(u.last_name), '') != '' THEN ' ' || btrim(u.last_name) ELSE '' END),
            phone = COALESCE(c.phone, u.phone),
            updated_at = now()
        FROM public.users u
        WHERE lower(c.email) = lower(u.email)
          AND u.deleted_at IS NULL
          AND lower(COALESCE(btrim(c.name), '')) IN ('', 'customer', 'guest')
          AND lower(COALESCE(btrim(u.first_name), '')) NOT IN ('', 'customer', 'guest')
    """))


def downgrade() -> None:
    # Data-only backfill migration: no structural schema changes to revert.
    pass
