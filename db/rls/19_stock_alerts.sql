-- Stock Alerts RLS & App Role Grants
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'emivo_app') THEN
        IF EXISTS (SELECT 1 FROM information_schema.tables
                   WHERE table_schema = 'public' AND table_name = 'stock_alerts') THEN
            GRANT SELECT, INSERT, UPDATE, DELETE ON public.stock_alerts TO emivo_app;
        END IF;
    END IF;
END $$;

ALTER TABLE IF EXISTS public.stock_alerts ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.stock_alerts FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS stock_alerts_staff_all ON public.stock_alerts;
CREATE POLICY stock_alerts_staff_all ON public.stock_alerts
    FOR ALL
    USING (public.elektrix_is_staff())
    WITH CHECK (public.elektrix_is_staff());

DROP POLICY IF EXISTS stock_alerts_store_upsert ON public.stock_alerts;
CREATE POLICY stock_alerts_store_upsert ON public.stock_alerts
    FOR ALL
    USING (
        NULLIF(current_setting('app.business_id', true), '') IS NOT NULL
        OR (user_id IS NOT NULL AND user_id::text = NULLIF(current_setting('app.user_id', true), ''))
    )
    WITH CHECK (
        NULLIF(current_setting('app.business_id', true), '') IS NOT NULL
        OR (user_id IS NOT NULL AND user_id::text = NULLIF(current_setting('app.user_id', true), ''))
    );
