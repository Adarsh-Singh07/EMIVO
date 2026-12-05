"""Add stock_alerts RLS policies and notify users missing a real email.

Revision ID: 20261205_1400
Revises: 20261205_1200
Create Date: 2026-12-05 14:00:00.000000
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20261205_1400"
down_revision: Union[str, None] = "20261205_1200"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    statements = [
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'emivo_app') THEN
                IF EXISTS (SELECT 1 FROM information_schema.tables
                           WHERE table_schema = 'public' AND table_name = 'stock_alerts') THEN
                    GRANT SELECT, INSERT, UPDATE, DELETE ON public.stock_alerts TO emivo_app;
                END IF;
            END IF;
        END $$
        """,
        "ALTER TABLE IF EXISTS public.stock_alerts ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE IF EXISTS public.stock_alerts FORCE ROW LEVEL SECURITY",
        "DROP POLICY IF EXISTS stock_alerts_staff_all ON public.stock_alerts",
        """
        CREATE POLICY stock_alerts_staff_all ON public.stock_alerts
            FOR ALL
            USING (public.elektrix_is_staff())
            WITH CHECK (public.elektrix_is_staff())
        """,
        "DROP POLICY IF EXISTS stock_alerts_store_upsert ON public.stock_alerts",
        """
        CREATE POLICY stock_alerts_store_upsert ON public.stock_alerts
            FOR ALL
            USING (
                NULLIF(current_setting('app.business_id', true), '') IS NOT NULL
                OR (user_id IS NOT NULL AND user_id::text = NULLIF(current_setting('app.user_id', true), ''))
            )
            WITH CHECK (
                NULLIF(current_setting('app.business_id', true), '') IS NOT NULL
                OR (user_id IS NOT NULL AND user_id::text = NULLIF(current_setting('app.user_id', true), ''))
            )
        """,
        # Notify active users without a deliverable email (e.g. phone-OTP @users.elektrix.in)
        """
        INSERT INTO public.notifications (id, user_id, type, title, body, link, data, created_at)
        SELECT
            gen_random_uuid()::text,
            u.id,
            'account.email_required',
            'Add your email address',
            'Add your email address to receive order confirmations, GST invoices, and back-in-stock alerts.',
            '/account/profile?setup=email',
            '{"action": "setup_email"}'::jsonb,
            now()
        FROM public.users u
        WHERE u.deleted_at IS NULL
          AND u.is_active = true
          AND (
              u.email IS NULL
              OR btrim(u.email) = ''
              OR lower(u.email) LIKE '%@users.elektrix.in'
          )
          AND NOT EXISTS (
              SELECT 1 FROM public.notifications n
              WHERE n.user_id = u.id
                AND n.type = 'account.email_required'
                AND n.read_at IS NULL
          )
        """,
    ]
    for stmt in statements:
        op.execute(stmt)


def downgrade() -> None:
    statements = [
        "DROP POLICY IF EXISTS stock_alerts_store_upsert ON public.stock_alerts",
        "DROP POLICY IF EXISTS stock_alerts_staff_all ON public.stock_alerts",
        "DELETE FROM public.notifications WHERE type = 'account.email_required'",
    ]
    for stmt in statements:
        op.execute(stmt)
