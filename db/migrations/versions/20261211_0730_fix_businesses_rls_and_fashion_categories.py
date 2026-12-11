"""Fix businesses/business_members RLS for admin seller creation and ensure Fashion root category exists.

Revision ID: 20261211_0730
Revises: 20261205_1400
Create Date: 2026-12-11 07:30:00.000000
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20261211_0730"
down_revision: Union[str, None] = "20261205_1400"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    statements = [
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'emivo_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON public.businesses TO emivo_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON public.business_members TO emivo_app;
            END IF;
        END $$
        """,
        "ALTER TABLE IF EXISTS public.businesses ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE IF EXISTS public.businesses FORCE ROW LEVEL SECURITY",
        'DROP POLICY IF EXISTS "Staff can manage businesses" ON public.businesses',
        """
        CREATE POLICY "Staff can manage businesses"
            ON public.businesses
            FOR ALL
            USING (public.elektrix_is_staff())
            WITH CHECK (public.elektrix_is_staff())
        """,
        "ALTER TABLE IF EXISTS public.business_members ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE IF EXISTS public.business_members FORCE ROW LEVEL SECURITY",
        'DROP POLICY IF EXISTS "Staff can manage business members" ON public.business_members',
        """
        CREATE POLICY "Staff can manage business members"
            ON public.business_members
            FOR ALL
            USING (public.elektrix_is_staff())
            WITH CHECK (public.elektrix_is_staff())
        """,
        # Deduplicate any accidental duplicate business_members rows before enforcing uniqueness
        """
        DELETE FROM public.business_members a
        USING public.business_members b
        WHERE a.ctid < b.ctid
          AND a.business_id = b.business_id
          AND a.user_id = b.user_id
        """,
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_business_members_bid_uid ON public.business_members (business_id, user_id)",
        # Ensure top-level 'Fashion' category exists for the canonical store business
        """
        INSERT INTO public.categories (id, business_id, name, slug, parent_id, position, icon, status)
        SELECT
            gen_random_uuid()::text,
            b.id,
            'Fashion',
            'fashion',
            NULL,
            7,
            'Shirt',
            'APPROVED'
        FROM public.businesses b
        WHERE COALESCE(b.is_seller, false) = false
          AND NOT EXISTS (
              SELECT 1 FROM public.categories c
              WHERE c.business_id = b.id
                AND (lower(c.slug) = 'fashion' OR lower(trim(c.name)) = 'fashion')
                AND c.parent_id IS NULL
          )
        ORDER BY b.created_at ASC
        LIMIT 1
        """,
    ]
    for stmt in statements:
        op.execute(stmt)


def downgrade() -> None:
    statements = [
        "DROP INDEX IF EXISTS uq_business_members_bid_uid",
        'DROP POLICY IF EXISTS "Staff can manage business members" ON public.business_members',
        'DROP POLICY IF EXISTS "Staff can manage businesses" ON public.businesses',
    ]
    for stmt in statements:
        op.execute(stmt)
