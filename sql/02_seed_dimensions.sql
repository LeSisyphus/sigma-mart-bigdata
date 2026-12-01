-- Dimensi statis (tidak berasal dari sumber transaksi). Idempoten.
INSERT INTO dwh.dim_jam (jam_key, label, segmen)
SELECT h, lpad(h::text,2,'0') || ':00',
       CASE WHEN h < 6 THEN 'Dini hari'
            WHEN h < 11 THEN 'Pagi'
            WHEN h < 15 THEN 'Siang'
            WHEN h < 18 THEN 'Sore'
            ELSE 'Malam' END
FROM generate_series(0,23) h
ON CONFLICT (jam_key) DO NOTHING;

INSERT INTO dwh.dim_status_bayar (status_key, status) VALUES
 (1,'Lunas'), (2,'Belum Lunas')
ON CONFLICT (status_key) DO NOTHING;

-- Kode cuaca WMO yang dipakai Open-Meteo
INSERT INTO dwh.dim_kode_cuaca (kode_cuaca, deskripsi, kelompok) VALUES
 (0,'Cerah','Cerah'),(1,'Sebagian besar cerah','Cerah'),(2,'Berawan sebagian','Berawan'),(3,'Mendung','Berawan'),
 (45,'Kabut','Berawan'),(48,'Kabut beku','Berawan'),
 (51,'Gerimis ringan','Gerimis'),(53,'Gerimis sedang','Gerimis'),(55,'Gerimis lebat','Gerimis'),
 (61,'Hujan ringan','Hujan'),(63,'Hujan sedang','Hujan'),(65,'Hujan lebat','Hujan'),
 (80,'Hujan lokal ringan','Hujan'),(81,'Hujan lokal sedang','Hujan'),(82,'Hujan lokal lebat','Hujan'),
 (95,'Badai petir','Hujan'),(96,'Badai petir + es ringan','Hujan'),(99,'Badai petir + es lebat','Hujan')
ON CONFLICT (kode_cuaca) DO NOTHING;