-- =====================================================================
-- Data mart (materialized view) untuk dashboard dan machine learning.
-- Dibuat ulang bila belum ada; isinya diperbarui dengan REFRESH tiap batch.
-- =====================================================================

-- Mart 1: penjualan harian lengkap (satu baris per tanggal, termasuk hari tanpa transaksi)
CREATE MATERIALIZED VIEW IF NOT EXISTS mart.mv_penjualan_harian AS
WITH rentang AS (
    SELECT min(tanggal_key) AS awal, max(tanggal_key) AS akhir FROM dwh.fact_transaksi
), harian AS (
    SELECT tanggal_key,
           count(*)            AS jumlah_transaksi,
           sum(pendapatan)     AS omzet,
           sum(laba)           AS laba,
           sum(jumlah_item)    AS jumlah_item
    FROM dwh.fact_transaksi
    GROUP BY tanggal_key
)
SELECT d.tanggal_key, d.tanggal, d.hari, d.hari_ke, d.bulan, d.tahun, d.akhir_pekan,
       d.is_libur, d.nama_libur, d.jenis_libur, d.hari_ke_idul_fitri,
       coalesce(h.jumlah_transaksi, 0) AS jumlah_transaksi,
       coalesce(h.omzet, 0)            AS omzet,
       coalesce(h.laba, 0)             AS laba,
       coalesce(h.jumlah_item, 0)      AS jumlah_item,
       CASE WHEN h.jumlah_transaksi > 0 THEN round(h.omzet / h.jumlah_transaksi, 0) END AS rata2_nota,
       c.jam_hujan, c.suhu_rata2, c.kode_cuaca, k.kelompok AS kelompok_cuaca
FROM dwh.dim_tanggal d
CROSS JOIN rentang r
LEFT JOIN harian h               ON h.tanggal_key = d.tanggal_key
LEFT JOIN dwh.fact_cuaca_harian c ON c.tanggal_key = d.tanggal_key
LEFT JOIN dwh.dim_kode_cuaca k    ON k.kode_cuaca = c.kode_cuaca
WHERE d.tanggal_key BETWEEN r.awal AND r.akhir;

CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_harian ON mart.mv_penjualan_harian (tanggal_key);

-- Mart 2: kategori per bulan (porsi omzet dan margin)
CREATE MATERIALIZED VIEW IF NOT EXISTS mart.mv_kategori_bulanan AS
SELECT d.tahun, d.bulan, make_date(d.tahun, d.bulan, 1) AS bulan_awal,
       k.nama_kategori,
       sum(f.jumlah_transaksi) AS jumlah_transaksi,
       sum(f.kuantitas)        AS kuantitas,
       sum(f.omzet)            AS omzet,
       sum(f.laba)             AS laba,
       round(100 * sum(f.laba) / nullif(sum(f.omzet), 0), 2) AS margin_pct
FROM dwh.fact_penjualan_harian_kategori f
JOIN dwh.dim_tanggal d  USING (tanggal_key)
JOIN dwh.dim_kategori k USING (kategori_key)
GROUP BY d.tahun, d.bulan, k.nama_kategori;

CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_kat ON mart.mv_kategori_bulanan (tahun, bulan, nama_kategori);

-- Mart 3: produk per bulan dengan peringkat
CREATE MATERIALIZED VIEW IF NOT EXISTS mart.mv_produk_bulanan AS
SELECT d.tahun, d.bulan, make_date(d.tahun, d.bulan, 1) AS bulan_awal,
       p.produk_key, p.nama_produk, k.nama_kategori,
       sum(f.kuantitas) AS kuantitas, sum(f.subtotal) AS omzet, sum(f.laba) AS laba,
       rank() OVER (PARTITION BY d.tahun, d.bulan ORDER BY sum(f.subtotal) DESC) AS peringkat_omzet
FROM dwh.fact_item_penjualan f
JOIN dwh.dim_tanggal d  USING (tanggal_key)
JOIN dwh.dim_produk p   USING (produk_key)
JOIN dwh.dim_kategori k ON k.kategori_key = p.kategori_key
GROUP BY d.tahun, d.bulan, p.produk_key, p.nama_produk, k.nama_kategori;

CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_produk ON mart.mv_produk_bulanan (tahun, bulan, produk_key);

-- Mart 4: pola jam x hari (heatmap jam ramai)
CREATE MATERIALIZED VIEW IF NOT EXISTS mart.mv_jam_hari AS
SELECT d.hari_ke, d.hari, f.jam_key,
       count(*) AS jumlah_transaksi,
       sum(f.pendapatan) AS omzet
FROM dwh.fact_transaksi f
JOIN dwh.dim_tanggal d USING (tanggal_key)
GROUP BY d.hari_ke, d.hari, f.jam_key;

CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_jam ON mart.mv_jam_hari (hari_ke, jam_key);