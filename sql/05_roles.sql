-- =====================================================================
-- Hak akses berbasis peran (RBAC). Password diambil dari .env oleh
-- scripts/init_db.py; file ini hanya mengatur hak akses.
-- =====================================================================
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'etl_writer') THEN
        CREATE ROLE etl_writer NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mart_reader') THEN
        CREATE ROLE mart_reader NOLOGIN;
    END IF;
END $$;

-- ETL boleh menulis ke staging, DWH, ML, dan audit
GRANT USAGE ON SCHEMA stg, dwh, mart, ml, audit TO etl_writer;
GRANT ALL ON ALL TABLES IN SCHEMA stg, dwh, ml, audit TO etl_writer;
GRANT ALL ON ALL SEQUENCES IN SCHEMA dwh, ml, audit TO etl_writer;

-- Dashboard hanya membaca mart, hasil ML, dan ringkasan audit (bukan baris mentah)
GRANT USAGE ON SCHEMA mart, ml, audit TO mart_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA mart, ml TO mart_reader;
GRANT SELECT ON audit.etl_log, audit.dq_summary TO mart_reader;