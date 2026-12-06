-- =====================================================================
-- Analisis tambahan: estimasi komposisi gender pembeli per kategori.
-- Porsi gender berasal dari dataset acuan luar (Istanbul, Myanmar, GATS),
-- BUKAN dari catatan kasir. Diisi oleh src/sigmamart/gender.py.
-- =====================================================================

-- Tabel referensi: satu baris per kategori Sigma Mart per skenario acuan
CREATE TABLE IF NOT EXISTS dwh.ref_gender_kategori (
    nama_kategori    TEXT NOT NULL,
    skenario         TEXT NOT NULL,              -- Istanbul / Myanmar
    sumber_acuan     TEXT NOT NULL,              -- customer_shopping / supermarket_sales / gats / tidak_ada
    kategori_acuan   TEXT,                       -- mis. Food & Beverage, Health and beauty, Perokok dewasa
    n_acuan          INT,                        -- jumlah baris/responden acuan
    porsi_perempuan  NUMERIC(6,4) CHECK (porsi_perempuan BETWEEN 0 AND 1),
    porsi_laki       NUMERIC(6,4) CHECK (porsi_laki BETWEEN 0 AND 1),
    batch_id         TEXT NOT NULL,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (nama_kategori, skenario)
);

-- Mart 5: estimasi omzet per gender per kategori per bulan, untuk tiap skenario
CREATE MATERIALIZED VIEW IF NOT EXISTS mart.mv_estimasi_gender_bulanan AS
SELECT d.tahun, d.bulan, make_date(d.tahun, d.bulan, 1) AS bulan_awal,
       k.nama_kategori,
       coalesce(r.skenario, 'tanpa peta')     AS skenario,
       coalesce(r.sumber_acuan, 'tidak_ada')  AS sumber_acuan,
       r.kategori_acuan,
       r.n_acuan,
       r.porsi_perempuan,
       r.porsi_laki,
       sum(f.jumlah_transaksi) AS nota_memuat_kategori,
       sum(f.omzet)            AS omzet,
       round(sum(f.omzet) * r.porsi_perempuan, 0) AS est_omzet_perempuan,
       round(sum(f.omzet) * r.porsi_laki, 0)      AS est_omzet_laki
FROM dwh.fact_penjualan_harian_kategori f
JOIN dwh.dim_tanggal d  USING (tanggal_key)
JOIN dwh.dim_kategori k USING (kategori_key)
LEFT JOIN dwh.ref_gender_kategori r ON r.nama_kategori = k.nama_kategori
GROUP BY d.tahun, d.bulan, k.nama_kategori, r.skenario, r.sumber_acuan, r.kategori_acuan,
         r.n_acuan, r.porsi_perempuan, r.porsi_laki;

CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_gender
    ON mart.mv_estimasi_gender_bulanan (tahun, bulan, nama_kategori, skenario);

-- Hak akses (file ini berjalan setelah 05_roles.sql)
GRANT ALL ON dwh.ref_gender_kategori TO etl_writer;
GRANT SELECT ON mart.mv_estimasi_gender_bulanan TO mart_reader;