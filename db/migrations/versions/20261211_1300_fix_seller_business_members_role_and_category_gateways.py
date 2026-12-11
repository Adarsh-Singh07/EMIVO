"""Normalize seller business_members roles away from 'owner' and seed default category_gateways.

Revision ID: 20261211_1300
Revises: 20261211_0730
Create Date: 2026-12-11 13:00:00.000000
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20261211_1300"
down_revision: Union[str, None] = "20261211_0730"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    statements = [
        # Seller shop memberships must carry 'seller', never 'owner', so
        # seller owners are never displayed as platform Master Admins or
        # granted owner privileges via general auth.
        """
        UPDATE public.business_members bm
        SET role = 'seller',
            updated_at = now()
        FROM public.businesses b
        WHERE b.id = bm.business_id
          AND COALESCE(b.is_seller, false) = true
          AND bm.role <> 'seller'
        """,
        # Seed default category_gateways rule (Fashion -> Easebuzz, while store
        # default stays Cashfree) if not already saved in business_settings.
        """
        UPDATE public.business_settings bs
        SET config = jsonb_set(
                COALESCE(bs.config::jsonb, '{}'::jsonb),
                '{store,category_gateways}',
                '{"fashion": "easebuzz"}'::jsonb,
                true
            ),
            updated_at = now()
        FROM public.businesses b
        WHERE b.id = bs.business_id
          AND COALESCE(b.is_seller, false) = false
          AND (bs.config::jsonb -> 'store' -> 'category_gateways') IS NULL
          AND (bs.config::jsonb -> 'store') IS NOT NULL
        """,
    ]
    for stmt in statements:
        op.execute(stmt)


def downgrade() -> None:
    pass
