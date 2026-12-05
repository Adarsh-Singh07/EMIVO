"""Sync drifted seller_listings.mrp / products.price after seller price updates.

Revision ID: 20261205_1200
Revises: 20261205_1000
Create Date: 2026-12-05 16:40:00+05:30
"""
from alembic import op

revision = "20261205_1200"
down_revision = "20261205_1000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Where the author's master product MRP was updated newer/higher than their
    # own seller_listing MRP (because update_seller_product previously updated
    # products.mrp without updating seller_listings.mrp), sync seller_listings.mrp.
    op.execute("""
        UPDATE seller_listings sl
        SET mrp = p.mrp,
            updated_at = NOW()
        FROM products p
        WHERE sl.product_id = p.id
          AND sl.seller_id = p.seller_id
          AND p.mrp IS NOT NULL
          AND p.mrp >= sl.price
          AND p.mrp IS DISTINCT FROM sl.mrp
          AND p.updated_at >= sl.updated_at
    """)

    # 2. Align products.price / products.mrp with the winning active seller offer.
    op.execute("""
        WITH winning AS (
            SELECT DISTINCT ON (sl.product_id)
                   sl.product_id, sl.price, sl.mrp
            FROM seller_listings sl
            WHERE sl.is_active = TRUE
            ORDER BY sl.product_id, (sl.stock > 0) DESC, sl.price ASC, sl.rating DESC
        )
        UPDATE products p
        SET price = w.price,
            mrp = COALESCE(w.mrp, p.mrp),
            updated_at = NOW()
        FROM winning w
        WHERE p.id = w.product_id
          AND (p.price IS DISTINCT FROM w.price OR (w.mrp IS NOT NULL AND p.mrp IS DISTINCT FROM w.mrp))
    """)


def downgrade() -> None:
    # Data sync cannot losslessly infer pre-repair values; leave safe no-op.
    pass
