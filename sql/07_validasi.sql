-- =====================================================================
-- Query validation: pemeriksaan pasca-load dan query analitik contoh.
-- Dijalankan setelah load DWH. Kode yang sama dipakai otomatis oleh
-- src/sigmamart/pipeline.py (validate_dwh, V1-V6) dan scripts/scale_test.py (Q1-Q3).
--
-- Cara menjalankan manual (dari host):
--   docker compose exec -T postgres psql -U sigma -d sigma_dwh < sql/07_validasi.sql
-- Hasil yang benar: kolom failed_rows bernilai 0 untuk semua baris V1-V6.
-- =====================================================================

-- ---------- A. Validasi integritas dan rekonsiliasi (V1-V6) ----------
SELECT 'V1 item tanpa transaksi (FK)' AS check_name, count(*) AS failed_rows
FROM dwh.fact_item_penjualan f
LEFT JOIN dwh.fact_transaksi t USING (transaksi_key)
WHERE t.transaksi_key IS NULL
UNION ALL
SELECT 'V2 item tanpa produk (FK)', count(*)
FROM dwh.fact_item_penjualan f
LEFT JOIN dwh.dim_produk p USING (produk_key)
WHERE p.produk_key IS NULL
UNION ALL
SELECT 'V3 transaksi tanpa tanggal (FK)', count(*)
FROM dwh.fact_transaksi f
LEFT JOIN dwh.dim_tanggal d USING (tanggal_key)
WHERE d.tanggal_key IS NULL
UNION ALL
SELECT 'V4 pendapatan != jumlah subtotal item', count(*)
FROM (
    SELECT t.transaksi_key
    FROM dwh.fact_transaksi t
    JOIN dwh.fact_item_penjualan i USING (transaksi_key)
    GROUP BY t.transaksi_key, t.pendapatan
    HAVING abs(t.pendapatan - sum(i.subtotal)) > 1
) x
UNION ALL
SELECT 'V5 omzet agregat kategori != fakta item',
       CASE WHEN abs((SELECT sum(omzet) FROM dwh.fact_penjualan_harian_kategori)
                   - (SELECT sum(subtotal) FROM dwh.fact_item_penjualan)) > 1
            THEN 1 ELSE 0 END
UNION ALL
SELECT 'V6 transaksi_nk duplikat', count(*) - count(DISTINCT transaksi_nk)
FROM dwh.fact_transaksi;

-- ---------- B. Query analitik contoh (Q1-Q3) ----------
-- Q1: omzet per kategori per bulan (dari DWH)
SELECT d.tahun, d.bulan, k.nama_kategori, sum(f.subtotal) AS omzet
FROM dwh.fact_item_penjualan f
JOIN dwh.dim_tanggal d USING (tanggal_key)
JOIN dwh.dim_produk p USING (produk_key)
JOIN dwh.dim_kategori k ON k.kategori_key = p.kategori_key
GROUP BY 1, 2, 3
ORDER BY 1, 2, 4 DESC;

-- Q2: 10 produk terlaris (dari DWH)
SELECT p.nama_produk, sum(f.kuantitas) AS jumlah_terjual
FROM dwh.fact_item_penjualan f
JOIN dwh.dim_produk p USING (produk_key)
GROUP BY 1
ORDER BY jumlah_terjual DESC
LIMIT 10;

-- Q3: deret harian (dari data mart)
SELECT tanggal, jumlah_transaksi, omzet
FROM mart.mv_penjualan_harian
ORDER BY tanggal;
