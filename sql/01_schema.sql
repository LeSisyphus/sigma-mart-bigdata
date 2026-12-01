-- =====================================================================
-- Sigma Mart Big Data Platform - skema database (PostgreSQL 16)
-- Lapisan: stg (staging) -> dwh (galaxy schema) -> mart (data mart)
--          ml (hasil machine learning), audit (log, kualitas data)
-- Script ini idempoten: aman dijalankan berulang.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS stg;
CREATE SCHEMA IF NOT EXISTS dwh;
CREATE SCHEMA IF NOT EXISTS mart;
CREATE SCHEMA IF NOT EXISTS ml;
CREATE SCHEMA IF NOT EXISTS audit;

-- ---------------------------------------------------------------------
-- AUDIT: log batch, manifest ingestion, isu kualitas data, karantina
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit.etl_log (
    log_id        BIGSERIAL PRIMARY KEY,
    batch_id      TEXT        NOT NULL,
    task_name     TEXT        NOT NULL,
    status        TEXT        NOT NULL CHECK (status IN ('RUNNING','SUCCESS','FAILED','SKIPPED','WARNING')),
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at      TIMESTAMPTZ,
    duration_sec  NUMERIC(10,2),
    rows_in       BIGINT,
    rows_out      BIGINT,
    rows_rejected BIGINT,
    message       TEXT
);
CREATE INDEX IF NOT EXISTS ix_etl_log_batch ON audit.etl_log (batch_id);

CREATE TABLE IF NOT EXISTS audit.ingest_manifest (
    sha256        CHAR(64)    PRIMARY KEY,
    source_system TEXT        NOT NULL,
    file_name     TEXT        NOT NULL,
    lake_key      TEXT        NOT NULL,
    size_bytes    BIGINT      NOT NULL,
    n_rows        BIGINT,
    batch_id      TEXT        NOT NULL,
    ingested_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS audit.dq_issue_log (
    issue_id     BIGSERIAL PRIMARY KEY,
    batch_id     TEXT        NOT NULL,
    rule_id      TEXT        NOT NULL,
    rule_name    TEXT        NOT NULL,
    severity     TEXT        NOT NULL CHECK (severity IN ('REJECT','WARN','FIXED')),
    entity       TEXT        NOT NULL,
    record_ref   TEXT,
    source_file  TEXT,
    detail       TEXT,
    logged_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_dq_batch ON audit.dq_issue_log (batch_id, rule_id);

CREATE TABLE IF NOT EXISTS audit.dq_summary (
    batch_id      TEXT    NOT NULL,
    check_name    TEXT    NOT NULL,
    dimension     TEXT    NOT NULL,   -- completeness, validity, uniqueness, consistency, integrity
    checked_rows  BIGINT  NOT NULL,
    failed_rows   BIGINT  NOT NULL,
    pass_rate     NUMERIC(7,4) NOT NULL,
    PRIMARY KEY (batch_id, check_name)
);

-- ---------------------------------------------------------------------
-- STAGING: salinan hasil transform sebelum dimuat ke DWH (dikosongkan tiap batch)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stg.transaksi (
    transaksi_nk  TEXT PRIMARY KEY,
    waktu         TIMESTAMP NOT NULL,
    pendapatan    NUMERIC(14,2) NOT NULL,
    modal         NUMERIC(14,2) NOT NULL,
    laba          NUMERIC(14,2) NOT NULL,
    status_bayar  TEXT NOT NULL,
    jumlah_item   INT NOT NULL,
    jumlah_jenis  INT NOT NULL,
    flag_jual_rugi BOOLEAN NOT NULL,
    source_file   TEXT NOT NULL,
    batch_id      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stg.item (
    item_nk       TEXT PRIMARY KEY,
    transaksi_nk  TEXT NOT NULL,
    nama_kunci    TEXT NOT NULL,
    nama_produk   TEXT NOT NULL,
    kategori      TEXT NOT NULL,
    kuantitas     NUMERIC(12,2) NOT NULL,
    harga_modal   NUMERIC(14,2) NOT NULL,
    harga_jual    NUMERIC(14,2) NOT NULL,
    subtotal      NUMERIC(14,2) NOT NULL,
    batch_id      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stg.cuaca_harian (
    tanggal       DATE PRIMARY KEY,
    kode_cuaca    INT,
    suhu_rata2    NUMERIC(5,2),
    suhu_min      NUMERIC(5,2),
    suhu_maks     NUMERIC(5,2),
    jam_hujan     NUMERIC(5,2),
    sumber        TEXT NOT NULL,
    batch_id      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stg.kalender (
    tanggal_key        INT PRIMARY KEY,
    tanggal            DATE NOT NULL,
    hari               TEXT NOT NULL,
    hari_ke            SMALLINT NOT NULL,
    minggu_iso         SMALLINT NOT NULL,
    bulan              SMALLINT NOT NULL,
    nama_bulan         TEXT NOT NULL,
    kuartal            SMALLINT NOT NULL,
    tahun              SMALLINT NOT NULL,
    akhir_pekan        BOOLEAN NOT NULL,
    is_libur           BOOLEAN NOT NULL,
    nama_libur         TEXT,
    jenis_libur        TEXT NOT NULL,
    hari_ke_idul_fitri SMALLINT
);

-- ---------------------------------------------------------------------
-- DWH: galaxy schema (4 fakta berbagi dimensi; dim_produk -> dim_kategori = snowflake)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dwh.dim_tanggal (
    tanggal_key        INT PRIMARY KEY,           -- YYYYMMDD
    tanggal            DATE NOT NULL UNIQUE,
    hari               TEXT NOT NULL,
    hari_ke            SMALLINT NOT NULL,          -- 1=Senin ... 7=Minggu
    minggu_iso         SMALLINT NOT NULL,
    bulan              SMALLINT NOT NULL,
    nama_bulan         TEXT NOT NULL,
    kuartal            SMALLINT NOT NULL,
    tahun              SMALLINT NOT NULL,
    akhir_pekan        BOOLEAN NOT NULL,
    is_libur           BOOLEAN NOT NULL,
    nama_libur         TEXT,
    jenis_libur        TEXT NOT NULL,             -- Hari Biasa / Libur Nasional / Cuti Bersama
    hari_ke_idul_fitri SMALLINT                   -- -7..+3 terhadap hari pertama Idul Fitri, lainnya NULL
);

CREATE TABLE IF NOT EXISTS dwh.dim_jam (
    jam_key   SMALLINT PRIMARY KEY,              -- 0..23
    label     TEXT NOT NULL,
    segmen    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dwh.dim_kategori (
    kategori_key   SERIAL PRIMARY KEY,
    nama_kategori  TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS dwh.dim_produk (
    produk_key     SERIAL PRIMARY KEY,
    nama_kunci     TEXT NOT NULL UNIQUE,          -- natural key hasil standarisasi
    nama_produk    TEXT NOT NULL,
    kategori_key   INT  NOT NULL REFERENCES dwh.dim_kategori(kategori_key),
    pertama_terjual DATE,
    terakhir_terjual DATE,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()   -- SCD Type 1
);

CREATE TABLE IF NOT EXISTS dwh.dim_status_bayar (
    status_key  SMALLINT PRIMARY KEY,
    status      TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS dwh.dim_kode_cuaca (
    kode_cuaca  INT PRIMARY KEY,
    deskripsi   TEXT NOT NULL,
    kelompok    TEXT NOT NULL
);

-- Fakta 1: transaksi (grain: 1 nota)
CREATE TABLE IF NOT EXISTS dwh.fact_transaksi (
    transaksi_key  BIGSERIAL PRIMARY KEY,
    transaksi_nk   TEXT NOT NULL UNIQUE,
    tanggal_key    INT NOT NULL REFERENCES dwh.dim_tanggal(tanggal_key),
    jam_key        SMALLINT NOT NULL REFERENCES dwh.dim_jam(jam_key),
    status_key     SMALLINT NOT NULL REFERENCES dwh.dim_status_bayar(status_key),
    waktu          TIMESTAMP NOT NULL,
    pendapatan     NUMERIC(14,2) NOT NULL,
    modal          NUMERIC(14,2) NOT NULL,
    laba           NUMERIC(14,2) NOT NULL,
    jumlah_item    INT NOT NULL,
    jumlah_jenis   INT NOT NULL,
    flag_jual_rugi BOOLEAN NOT NULL,
    source_file    TEXT NOT NULL,
    batch_id       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ft_tanggal ON dwh.fact_transaksi (tanggal_key);

-- Fakta 2: item penjualan (grain: 1 baris barang dalam 1 nota)
CREATE TABLE IF NOT EXISTS dwh.fact_item_penjualan (
    item_key       BIGSERIAL PRIMARY KEY,
    item_nk        TEXT NOT NULL UNIQUE,
    transaksi_key  BIGINT NOT NULL REFERENCES dwh.fact_transaksi(transaksi_key),
    produk_key     INT    NOT NULL REFERENCES dwh.dim_produk(produk_key),
    tanggal_key    INT    NOT NULL REFERENCES dwh.dim_tanggal(tanggal_key),
    kuantitas      NUMERIC(12,2) NOT NULL,
    harga_modal    NUMERIC(14,2) NOT NULL,
    harga_jual     NUMERIC(14,2) NOT NULL,
    subtotal       NUMERIC(14,2) NOT NULL,
    laba           NUMERIC(14,2) NOT NULL,
    batch_id       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_fi_tanggal ON dwh.fact_item_penjualan (tanggal_key);
CREATE INDEX IF NOT EXISTS ix_fi_produk  ON dwh.fact_item_penjualan (produk_key);

-- Fakta 3: agregat harian per kategori (grain: 1 kategori x 1 hari)
CREATE TABLE IF NOT EXISTS dwh.fact_penjualan_harian_kategori (
    tanggal_key      INT NOT NULL REFERENCES dwh.dim_tanggal(tanggal_key),
    kategori_key     INT NOT NULL REFERENCES dwh.dim_kategori(kategori_key),
    jumlah_transaksi INT NOT NULL,
    kuantitas        NUMERIC(14,2) NOT NULL,
    omzet            NUMERIC(16,2) NOT NULL,
    laba             NUMERIC(16,2) NOT NULL,
    batch_id         TEXT NOT NULL,
    PRIMARY KEY (tanggal_key, kategori_key)
);

-- Fakta 4: cuaca harian (periodic snapshot, grain: 1 hari)
CREATE TABLE IF NOT EXISTS dwh.fact_cuaca_harian (
    tanggal_key  INT PRIMARY KEY REFERENCES dwh.dim_tanggal(tanggal_key),
    kode_cuaca   INT REFERENCES dwh.dim_kode_cuaca(kode_cuaca),
    suhu_rata2   NUMERIC(5,2),
    suhu_min     NUMERIC(5,2),
    suhu_maks    NUMERIC(5,2),
    jam_hujan    NUMERIC(5,2),
    sumber       TEXT NOT NULL,
    batch_id     TEXT NOT NULL
);

-- ---------------------------------------------------------------------
-- ML: hasil eksperimen dan prediksi
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ml.model_run (
    run_id        TEXT NOT NULL,
    model_name    TEXT NOT NULL,
    feature_set   TEXT NOT NULL,
    split         TEXT NOT NULL,              -- test / cv
    mae           NUMERIC(10,3),
    rmse          NUMERIC(10,3),
    mape          NUMERIC(10,3),
    r2            NUMERIC(10,4),
    mae_lebaran   NUMERIC(10,3),          -- MAE khusus jendela H-7..H+3 Idul Fitri
    val_mae       NUMERIC(10,3),          -- MAE periode validasi (dasar pemilihan model)
    n_train       INT,
    n_test        INT,
    params        TEXT,
    is_selected   BOOLEAN NOT NULL DEFAULT false,
    trained_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, model_name, split)
);

CREATE TABLE IF NOT EXISTS ml.forecast_harian (
    run_id      TEXT NOT NULL,
    tanggal     DATE NOT NULL,
    tipe        TEXT NOT NULL CHECK (tipe IN ('test','future')),
    model_name  TEXT NOT NULL,
    aktual      NUMERIC(10,2),
    prediksi    NUMERIC(10,2) NOT NULL,
    batas_bawah NUMERIC(10,2),
    batas_atas  NUMERIC(10,2),
    PRIMARY KEY (run_id, tanggal, model_name)
);

CREATE TABLE IF NOT EXISTS ml.feature_importance (
    run_id      TEXT NOT NULL,
    model_name  TEXT NOT NULL,
    feature     TEXT NOT NULL,
    importance  NUMERIC(12,6) NOT NULL,
    PRIMARY KEY (run_id, model_name, feature)
);