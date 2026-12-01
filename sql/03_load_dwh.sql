-- =====================================================================
-- Load stg -> dwh (dijalankan dalam satu transaksi oleh src/sigmamart/load.py)
-- Placeholder :batch_id diganti oleh Python sebelum eksekusi.
-- Semua perintah memakai UPSERT (ON CONFLICT) sehingga aman dijalankan ulang.
-- Urutan: dimensi dulu, lalu fakta.
-- =====================================================================

-- 1. dim_tanggal (kalender + atribut libur dari sumber eksternal)
INSERT INTO dwh.dim_tanggal
SELECT tanggal_key, tanggal, hari, hari_ke, minggu_iso, bulan, nama_bulan, kuartal, tahun,
       akhir_pekan, is_libur, nama_libur, jenis_libur, hari_ke_idul_fitri
FROM stg.kalender
ON CONFLICT (tanggal_key) DO UPDATE
SET is_libur = EXCLUDED.is_libur,
    nama_libur = EXCLUDED.nama_libur,
    jenis_libur = EXCLUDED.jenis_libur,
    hari_ke_idul_fitri = EXCLUDED.hari_ke_idul_fitri;

-- 2. dim_kategori
INSERT INTO dwh.dim_kategori (nama_kategori)
SELECT DISTINCT kategori FROM stg.item
ON CONFLICT (nama_kategori) DO NOTHING;

-- 3. dim_produk (SCD Type 1: nama dan kategori ditimpa, rentang tanggal diperluas)
INSERT INTO dwh.dim_produk (nama_kunci, nama_produk, kategori_key, pertama_terjual, terakhir_terjual)
SELECT p.nama_kunci, p.nama_produk, k.kategori_key, p.pertama, p.terakhir
FROM (
    SELECT i.nama_kunci,
           mode() WITHIN GROUP (ORDER BY i.nama_produk) AS nama_produk,
           mode() WITHIN GROUP (ORDER BY i.kategori)    AS kategori,
           min(t.waktu)::date AS pertama,
           max(t.waktu)::date AS terakhir
    FROM stg.item i
    JOIN stg.transaksi t USING (transaksi_nk)
    GROUP BY i.nama_kunci
) p
JOIN dwh.dim_kategori k ON k.nama_kategori = p.kategori
ON CONFLICT (nama_kunci) DO UPDATE
SET nama_produk      = EXCLUDED.nama_produk,
    kategori_key     = EXCLUDED.kategori_key,
    pertama_terjual  = LEAST(dwh.dim_produk.pertama_terjual, EXCLUDED.pertama_terjual),
    terakhir_terjual = GREATEST(dwh.dim_produk.terakhir_terjual, EXCLUDED.terakhir_terjual),
    updated_at       = now();

-- 4. fact_transaksi (grain: 1 nota)
INSERT INTO dwh.fact_transaksi
      (transaksi_nk, tanggal_key, jam_key, status_key, waktu, pendapatan, modal, laba,
       jumlah_item, jumlah_jenis, flag_jual_rugi, source_file, batch_id)
SELECT t.transaksi_nk,
       to_char(t.waktu, 'YYYYMMDD')::int,
       extract(hour FROM t.waktu)::smallint,
       s.status_key,
       t.waktu, t.pendapatan, t.modal, t.laba,
       t.jumlah_item, t.jumlah_jenis, t.flag_jual_rugi, t.source_file, ':batch_id'
FROM stg.transaksi t
JOIN dwh.dim_status_bayar s ON s.status = t.status_bayar
ON CONFLICT (transaksi_nk) DO UPDATE
SET pendapatan = EXCLUDED.pendapatan,
    modal      = EXCLUDED.modal,
    laba       = EXCLUDED.laba,
    status_key = EXCLUDED.status_key,
    flag_jual_rugi = EXCLUDED.flag_jual_rugi,
    batch_id   = EXCLUDED.batch_id;

-- 5. fact_item_penjualan (grain: 1 barang dalam 1 nota)
INSERT INTO dwh.fact_item_penjualan
      (item_nk, transaksi_key, produk_key, tanggal_key, kuantitas, harga_modal, harga_jual, subtotal, laba, batch_id)
SELECT i.item_nk, ft.transaksi_key, p.produk_key, ft.tanggal_key,
       i.kuantitas, i.harga_modal, i.harga_jual, i.subtotal,
       i.subtotal - i.harga_modal * i.kuantitas, ':batch_id'
FROM stg.item i
JOIN dwh.fact_transaksi ft USING (transaksi_nk)
JOIN dwh.dim_produk p      USING (nama_kunci)
ON CONFLICT (item_nk) DO UPDATE
SET produk_key  = EXCLUDED.produk_key,
    kuantitas   = EXCLUDED.kuantitas,
    harga_modal = EXCLUDED.harga_modal,
    harga_jual  = EXCLUDED.harga_jual,
    subtotal    = EXCLUDED.subtotal,
    laba        = EXCLUDED.laba,
    batch_id    = EXCLUDED.batch_id;

-- 6. fact_penjualan_harian_kategori (agregat): hitung ulang hanya tanggal yang tersentuh batch ini
DELETE FROM dwh.fact_penjualan_harian_kategori
WHERE tanggal_key IN (SELECT DISTINCT to_char(waktu, 'YYYYMMDD')::int FROM stg.transaksi);

INSERT INTO dwh.fact_penjualan_harian_kategori
      (tanggal_key, kategori_key, jumlah_transaksi, kuantitas, omzet, laba, batch_id)
SELECT fi.tanggal_key, p.kategori_key,
       count(DISTINCT fi.transaksi_key), sum(fi.kuantitas), sum(fi.subtotal), sum(fi.laba), ':batch_id'
FROM dwh.fact_item_penjualan fi
JOIN dwh.dim_produk p USING (produk_key)
WHERE fi.tanggal_key IN (SELECT DISTINCT to_char(waktu, 'YYYYMMDD')::int FROM stg.transaksi)
GROUP BY fi.tanggal_key, p.kategori_key;

-- 7. fact_cuaca_harian (periodic snapshot)
INSERT INTO dwh.fact_cuaca_harian
      (tanggal_key, kode_cuaca, suhu_rata2, suhu_min, suhu_maks, jam_hujan, sumber, batch_id)
SELECT to_char(c.tanggal, 'YYYYMMDD')::int, c.kode_cuaca, c.suhu_rata2, c.suhu_min, c.suhu_maks,
       c.jam_hujan, c.sumber, ':batch_id'
FROM stg.cuaca_harian c
JOIN dwh.dim_tanggal d ON d.tanggal = c.tanggal
ON CONFLICT (tanggal_key) DO UPDATE
SET kode_cuaca = EXCLUDED.kode_cuaca,
    suhu_rata2 = EXCLUDED.suhu_rata2,
    suhu_min   = EXCLUDED.suhu_min,
    suhu_maks  = EXCLUDED.suhu_maks,
    jam_hujan  = EXCLUDED.jam_hujan,
    sumber     = EXCLUDED.sumber,
    batch_id   = EXCLUDED.batch_id;