# Sigma Mart Big Data Platform

Proyek UAS Kecerdasan Bisnis (bidang Big Data), Program Studi Teknologi Informasi, Universitas Lambung Mangkurat.
Disusun oleh Muhammad Maulana Azhari (NIM 2410817210003).

Pipeline Big Data end-to-end untuk data transaksi toko sembako **Sigma Mart** (Banjarmasin) yang dicatat lewat
aplikasi kasir CrediBook. Data mengalir otomatis dari sumber sampai dashboard:

```
Sumber → Ingestion → Data Lake (MinIO) → Transform + Quality Gate → Data Warehouse (PostgreSQL)
       → Data Mart → Machine Learning (forecast 7 hari) → Dashboard (Streamlit) → Insight
                     ↑ semua tahap diorkestrasi Apache Airflow ↑
```

![Arsitektur](docs/diagrams/arsitektur.png)

## Ringkasan hasil

| Aspek | Hasil |
|---|---|
| Data bersih | 32.633 transaksi, 68.618 baris barang, 1.731 produk, 11 kategori, 773 hari (30 Agu 2024 – 11 Okt 2026) |
| Kualitas data | 87 nota duplikat dan 4 nota tanpa rincian dikarantina; rasio invalid 0,0123% (ambang 2%); validasi pasca-load V1–V6 lolos |
| Model terpilih | Ridge + fitur libur (tuned): MAE uji 5,47 transaksi/hari (baseline 5,71); MAE periode Lebaran 6,78 (≈41% lebih kecil dari baseline) |
| Uji skala | Data 10× (686.180 baris barang) selesai dalam 138,6 detik; query data mart tetap ≈1,6 ms |
| Disaster recovery | Schema `dwh` dihapus lalu dipulihkan dalam ±2 menit 15 detik, jumlah baris kembali 32.633 |

## Sumber data

| Sumber | Jenis | Format | Isi |
|---|---|---|---|
| CrediBook | internal | 17 file Excel (ekspor berkala) | 32.724 nota, 68.797 baris barang (101.521 baris Excel, 3,3 MB) |
| Open-Meteo Historical Weather | eksternal, API | JSON (inkremental) + arsip CSV | cuaca harian Banjarmasin (kode cuaca, suhu, jam hujan) |
| Kalender libur | eksternal, file | CSV (pemisah `;`) | libur nasional dan cuti bersama 2024–2026 |
| Master kategori produk | referensi | CSV | 1.717 nama produk → 11 kategori |
| Customer Shopping Dataset (Istanbul, Kaggle) | eksternal, file | CSV | 99.457 baris; acuan estimasi gender |
| Supermarket Sales (Myanmar, Kaggle) | eksternal, file | CSV | 1.000 baris; acuan estimasi gender |
| GATS Indonesia 2021 (WHO & Kemenkes) | eksternal, file | CSV | prevalensi perokok per jenis kelamin |

Format ekspor CrediBook tidak rapi: satu nota = satu baris kepala nota yang diikuti baris-baris barang,
tanggal memakai nama bulan Indonesia (`10 Des 2025 23:08`), nama produk tidak seragam, dan ada nota ganda.
Semua itu ditangani di `src/sigmamart/transform.py` dengan aturan kualitas R01–R14.

Data CrediBook dipakai dengan izin pemilik toko, sehingga repository ini **private**.

## Arsitektur

| Lapisan | Teknologi | Isi |
|---|---|---|
| Data lake | MinIO, bucket `sigma-datalake` | `raw/` (file asli, partisi `ingest_date=`), `clean/` (Parquet, partisi `batch_id=`), `quarantine/` (nota ditolak), `curated/` (snapshot mart, artefak model) |
| Staging | PostgreSQL schema `stg` | hasil transform per batch, dikosongkan setiap batch |
| Data warehouse | PostgreSQL schema `dwh` | galaxy schema: `fact_transaksi` (1 nota), `fact_item_penjualan` (1 baris barang), `fact_penjualan_harian_kategori` (1 kategori × 1 hari), `fact_cuaca_harian` (1 hari) + 6 dimensi |
| Data mart | PostgreSQL schema `mart` | 5 materialized view: penjualan harian, kategori bulanan, produk bulanan, jam × hari, estimasi gender |
| ML | PostgreSQL schema `ml` | `model_run`, `forecast_harian`, `feature_importance` |
| Audit | PostgreSQL schema `audit` | `etl_log`, `ingest_manifest`, `dq_issue_log`, `dq_summary` |
| Orkestrasi | Apache Airflow 2.10.5 | 3 DAG (lihat di bawah) |
| Dashboard | Streamlit 1.39 | 6 tab, membaca `mart`, `ml`, dan ringkasan `audit` saja |

### DAG Airflow

| DAG | Jadwal | Alur |
|---|---|---|
| `sigma_mart_etl_daily` | 00.30 WITA | `init_schema` → `ingest_credibook`, `ingest_external_files` → `ingest_weather_api` → `transform_stage` → `quality_gate` → `load_dwh` → `refresh_marts` → `validate_dwh` → `estimasi_gender` |
| `sigma_mart_ml_forecast` | dipicu dataset `mart.mv_penjualan_harian` | `train_and_forecast` |
| `sigma_mart_backup_daily` | 02.00 WITA | `backup_database` → `backup_raw_zone` |

Retry otomatis (2× dengan exponential backoff untuk ETL), callback kegagalan (`audit.notify_failure`, log + Telegram opsional),
dan quality gate yang gagal tanpa retry (`AirflowFailException`). Semua task tercatat di `audit.etl_log`.

## Struktur repository

```
airflow/dags/            3 DAG: ETL harian, ML forecast (dipicu dataset), backup harian
airflow/Dockerfile       image Airflow + pg_dump 16 + library pipeline
src/sigmamart/           modul pipeline: config, db, lake, audit, ingest, transform, pipeline, ml, backup, gender
sql/                     01 skema, 02 seed dimensi, 03 load (UPSERT), 04 data mart, 05 peran database, 06 estimasi gender, 07 query validation (V1-V6) dan query analitik Q1-Q3
dashboard/               aplikasi Streamlit (app.py) dan Dockerfile
scripts/                 run_pipeline.py (tanpa Airflow), scale_test.py, restore.sh, dev_env.sh
tests/                   unit test transform dan estimasi gender (pytest)
data/source/             ekspor CrediBook dan file eksternal
data/reference/          master kategori produk, peta kategori untuk estimasi gender
docker/postgres-init/    membuat database metadata Airflow saat volume Postgres pertama kali dibuat
docs/screenshots/        bukti eksekusi (Airflow, MinIO, DBeaver, dashboard, uji error, disaster recovery)
docs/diagrams/           diagram arsitektur dan grafik uji skala
docs/black-box-testing/  bukti black box testing dashboard (20 skenario BB-01 s.d. BB-20, uji ulang di uji-ulang/)
docs/scale_test_results.csv  hasil uji skalabilitas
backups/                 lokasi backup (di luar volume Docker, tidak di-commit)
```

## Menjalankan

### 1. Prasyarat

- Docker Desktop dengan memori 4–5 GB dan ruang disk kosong minimal sekitar 10 GB.
- Python 3.11 (hanya bila ingin menjalankan tes atau pipeline dari luar Docker).

### 2. Konfigurasi

```bash
cp .env.example .env
# ganti semua password di .env (MINIO_ROOT_PASSWORD minimal 8 karakter)
```

`.env` berisi password dan tidak di-commit (sudah ada di `.gitignore`).

### 3. Menyalakan layanan

```bash
docker compose up -d --build
docker compose ps          # tunggu postgres "healthy", airflow dan dashboard "Up"
```

| Layanan | Alamat | Login |
|---|---|---|
| Airflow | http://localhost:8080 | `AIRFLOW_ADMIN_USER` / `AIRFLOW_ADMIN_PASSWORD` |
| MinIO Console | http://localhost:9001 | `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD` |
| Dashboard | http://localhost:8501 | – |
| PostgreSQL | localhost:5433 | `DWH_USER` / `DWH_PASSWORD`, database `DWH_DB` |

Airflow butuh 1–2 menit setelah container jalan (migrasi database, membuat admin, menyalakan webserver).

### 4. Menjalankan pipeline

```bash
# proses ulang seluruh raw zone (pertama kali)
docker compose exec airflow airflow dags trigger sigma_mart_etl_daily -c '{"full_reprocess": true}'
```

Setelah `validate_dwh` selesai, DAG `sigma_mart_ml_forecast` berjalan otomatis dan menulis hasil ke schema `ml`.
Buka dashboard dan muat ulang halaman.

Menjalankan pipeline tanpa Airflow (dari laptop, memakai layanan Docker):

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
source scripts/dev_env.sh                     # memuat .env, mengarahkan ke localhost:5433 dan localhost:9000
python scripts/run_pipeline.py --init         # buat skema, peran, dan akun dashboard
python scripts/run_pipeline.py --full --ml    # proses ulang semua data lalu latih model
```

### 5. Perintah lain

```bash
# unit test (dari laptop, setelah venv aktif dan source scripts/dev_env.sh)
pytest -q tests

# uji skalabilitas (memakai database terpisah sigma_scale, hasil ke docs/scale_test_results.csv)
docker compose exec airflow python /opt/sigma/scripts/scale_test.py --factors 1 2 5 10

# query validation pasca-load (V1-V6 harus bernilai 0) dan query analitik Q1-Q3
docker compose exec -T postgres psql -U sigma -d sigma_dwh < sql/07_validasi.sql

# backup manual
docker compose exec airflow airflow dags trigger sigma_mart_backup_daily

# restore dari dump terbaru di backups/db/, lalu jalankan ulang ETL
./scripts/restore.sh
docker compose exec airflow airflow dags trigger sigma_mart_etl_daily
```

## Machine learning

- **Target:** jumlah transaksi per hari, 7 hari ke depan. Model memprediksi indeks terhadap rata-rata 28 hari yang
  berakhir 7 hari sebelumnya, lalu dikalikan kembali dengan rata-rata tersebut.
- **Fitur:** hari dalam minggu, rasio transaksi 7 dan 14 hari lalu, rata-rata 7 hari (internal); libur nasional,
  cuti bersama, jendela Idul Fitri (libur); jam hujan dan suhu (cuaca).
- **Pembagian data berdasarkan waktu:** latih s.d. 30 Jun 2025, validasi Jul–Des 2025 (memilih model), uji Jan–Okt 2026.
- **Kandidat:** baseline seasonal naive dan rata-rata 4 minggu, Ridge, Random Forest, Gradient Boosting
  (dengan/tanpa fitur libur dan cuaca), serta Ridge + libur dengan tuning alpha.
- **Terpilih:** Ridge + libur (tuned). Model bercuaca tidak boleh terpilih karena cuaca 7 hari ke depan belum diketahui.
- **Output:** `ml.model_run`, `ml.forecast_harian` (termasuk rentang 80%), `ml.feature_importance`,
  dan artefak `curated/models/<run_id>/` di MinIO.

## Analisis tambahan: estimasi gender pembeli

CrediBook tidak mencatat pembeli. Porsi gender diestimasi per kategori dari dataset acuan
(Istanbul, Myanmar, dan GATS Indonesia 2021 untuk rokok) lalu dikalikan ke omzet kategori yang sepadan
(`data/reference/peta_gender_kategori.csv`). Hasilnya hanya gambaran kasar (perempuan ±26–31% omzet
untuk seluruh periode) dan tidak dipakai sebagai fitur model.

## Keamanan

- `.env` tidak di-commit; gunakan `.env.example`.
- Peran database: `etl_writer` (menulis `stg`, `dwh`, `ml`, `audit`) dan `mart_reader` (hanya membaca `mart`, `ml`,
  `audit.etl_log`, `audit.dq_summary`). Dashboard login dengan akun `DASHBOARD_DB_USER` yang hanya anggota `mart_reader`.
- Password akun dashboard dibaca dari `.env` oleh `pipeline.init_db()`, tidak ditulis di repository.

## Troubleshooting

| Gejala | Penyebab | Solusi |
|---|---|---|
| Log Airflow `password authentication failed for user ...` | Password di `.env` diganti setelah volume Postgres dibuat. Postgres hanya membaca `POSTGRES_PASSWORD` saat volume pertama kali dibuat | `docker compose exec postgres psql -U <DWH_USER> -d <DWH_DB> -c "ALTER ROLE <DWH_USER> PASSWORD '<password baru>';"` lalu `docker compose up -d --force-recreate airflow`. Jangan `down -v` (menghapus data) |
| Nilai di `.env` tidak terbaca container | Variabel shell dari `source scripts/dev_env.sh` menimpa `.env` | Buka terminal baru atau `unset NAMA_VARIABEL`, lalu `docker compose up -d --force-recreate <service>`. `docker compose restart` tidak membaca ulang `.env` |
| Dashboard `password authentication failed for user "dashboard"` | Akun dashboard belum dibuat atau password beda | Isi `DASHBOARD_DB_USER` dan `DASHBOARD_DB_PASSWORD` di `.env`, jalankan `python scripts/run_pipeline.py --init` (atau trigger DAG ETL), lalu recreate dashboard |
| Restore gagal `unrecognized configuration parameter "transaction_timeout"` | Dump dibuat pg_dump 17 untuk server 16 | Sudah ditangani di `airflow/Dockerfile` (postgresql-client-16 + `PATH`). Build ulang: `docker compose build airflow` |
| Login Airflow "CSRF session token is missing" | Cookie lama | Buka `http://localhost:8080/login/` di jendela incognito |
| Docker Desktop "Disk full" / `no space left on device` | Disk penuh (image, cache build, uji skala) | Kosongkan disk, lalu `docker builder prune -af` dan `docker image prune -af` (tanpa `--volumes`) |
| MinIO terus restart | `MINIO_ROOT_PASSWORD` kurang dari 8 karakter | Perpanjang password di `.env`, recreate MinIO |
