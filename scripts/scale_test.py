"""Uji scalability & performance.

Data asli (17 ekspor CrediBook) DIREPLIKASI k kali sebagai simulasi k cabang toko
(skenario pertumbuhan volume). Replikasi hanya untuk mengukur waktu proses, BUKAN untuk analisis
atau melatih model. Setiap salinan diberi kolom 'cabang' agar natural key-nya unik.

Yang diukur per faktor k: waktu transform+validasi, staging (COPY), load DWH (UPSERT),
refresh data mart, latensi 3 query analitik, throughput (baris/detik), dan memori puncak proses.
Hasil disimpan ke docs/scale_test_results.csv. Database terpisah 'sigma_scale' dipakai
agar DWH utama tidak tercemar.

Jalankan di Docker:  docker compose exec airflow python /opt/sigma/scripts/scale_test.py --factors 1 2 5 10
"""
import argparse
import os
import resource
import sys
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from sigmamart import config  # noqa: E402
from sigmamart.pipeline import _baca_libur

SCALE_DB = "sigma_scale"


def create_scale_db():
    if config.DB_EXECUTOR == "psql":
        import subprocess
        env = dict(os.environ, PGPASSWORD=config.DWH_PASSWORD)
        base = ["psql", "-h", config.DWH_HOST, "-p", str(config.DWH_PORT), "-U", config.DWH_USER, "-d", config.DWH_DB]
        subprocess.run(base + ["-c", f"DROP DATABASE IF EXISTS {SCALE_DB}"], check=True, env=env, capture_output=True)
        subprocess.run(base + ["-c", f"CREATE DATABASE {SCALE_DB}"], check=True, env=env, capture_output=True)
    else:
        import psycopg2
        con = psycopg2.connect(host=config.DWH_HOST, port=config.DWH_PORT, user=config.DWH_USER,
                               password=config.DWH_PASSWORD, dbname=config.DWH_DB)
        con.autocommit = True
        with con.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS {SCALE_DB}")
            cur.execute(f"CREATE DATABASE {SCALE_DB}")
        con.close()
    config.DWH_DB = SCALE_DB   # semua koneksi berikutnya ke database uji


def timed(fn, *a, **k):
    t0 = time.perf_counter()
    out = fn(*a, **k)
    return out, time.perf_counter() - t0


QUERIES = {
    "Q1 omzet per kategori per bulan (DWH)":
        "SELECT d.tahun, d.bulan, k.nama_kategori, sum(f.subtotal) FROM dwh.fact_item_penjualan f "
        "JOIN dwh.dim_tanggal d USING (tanggal_key) JOIN dwh.dim_produk p USING (produk_key) "
        "JOIN dwh.dim_kategori k ON k.kategori_key = p.kategori_key GROUP BY 1,2,3",
    "Q2 10 produk terlaris (DWH)":
        "SELECT p.nama_produk, sum(f.kuantitas) q FROM dwh.fact_item_penjualan f JOIN dwh.dim_produk p USING (produk_key) "
        "GROUP BY 1 ORDER BY q DESC LIMIT 10",
    "Q3 deret harian (data mart)":
        "SELECT tanggal, jumlah_transaksi, omzet FROM mart.mv_penjualan_harian ORDER BY tanggal",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--factors", nargs="+", type=int, default=[1, 2, 5, 10])
    args = ap.parse_args()

    from sigmamart.transform import build_calendar, parse_files, transform_credibook, transform_weather

    files = [(f.name, f.read_bytes()) for f in sorted(config.SOURCE_CREDIBOOK.glob("*.xlsx"))]
    (h0, i0), t_parse = timed(parse_files, files)
    print(f"Parse {len(files)} file Excel: {t_parse:.1f} dtk ({len(h0)} nota, {len(i0)} baris barang)")
    libur = _baca_libur(next(config.SOURCE_EXTERNAL.glob("hari_libur*.csv")).read_bytes())
    wx_files = [(f"x/{f.name}", f.read_bytes()) for f in config.SOURCE_EXTERNAL.glob("open_meteo*.csv")]
    cuaca = transform_weather(wx_files)

    create_scale_db()
    from sigmamart import db as dbmod
    dbmod._db = None
    db = dbmod.get_db()
    for f in ["01_schema.sql", "02_seed_dimensions.sql", "04_marts.sql"]:
        db.execute_script(config.SQL_DIR / f)

    rows = []
    for k in args.factors:
        db.execute("TRUNCATE dwh.fact_item_penjualan, dwh.fact_transaksi, dwh.fact_penjualan_harian_kategori, "
                   "dwh.fact_cuaca_harian, dwh.dim_produk, dwh.dim_kategori, dwh.dim_tanggal CASCADE")
        h = pd.concat([h0.assign(cabang=c) for c in range(k)], ignore_index=True)
        i = pd.concat([i0.assign(cabang=c) for c in range(k)], ignore_index=True)
        res, t_tr = timed(transform_credibook, parsed=(h, i))
        tr, it = res["transaksi"], res["item"]
        start, end = tr["waktu"].min().date(), tr["waktu"].max().date() + timedelta(days=45)
        kal = build_calendar(start, end, libur)

        def stage():
            db.execute("TRUNCATE stg.transaksi, stg.item, stg.cuaca_harian, stg.kalender")
            db.copy_df("stg.transaksi", tr.assign(batch_id="scale"))
            db.copy_df("stg.item", it.assign(batch_id="scale"))
            db.copy_df("stg.cuaca_harian", cuaca[(cuaca.tanggal >= start) & (cuaca.tanggal <= end)].assign(batch_id="scale"))
            db.copy_df("stg.kalender", kal)
        _, t_stg = timed(stage)
        _, t_load = timed(db.execute_script, config.SQL_DIR / "03_load_dwh.sql", batch_id=f"scale_x{k}")

        def refresh():
            for mv in ["mv_penjualan_harian", "mv_kategori_bulanan", "mv_produk_bulanan", "mv_jam_hari"]:
                db.execute(f"REFRESH MATERIALIZED VIEW mart.{mv}")
        _, t_mart = timed(refresh)
        lat = {}
        for name, sql in QUERIES.items():
            ts = [timed(db.query_df, sql)[1] for _ in range(5)]
            lat[name] = sorted(ts)[2] * 1000      # median ms
        size_mb = float(db.scalar("SELECT pg_database_size(current_database())")) / 1e6
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak_mb = peak / 1e6 if sys.platform == "darwin" else peak / 1e3
        total = t_tr + t_stg + t_load + t_mart
        row = {"faktor": k, "nota": len(tr), "baris_barang": len(it), "transform_dtk": round(t_tr, 2),
               "staging_dtk": round(t_stg, 2), "load_dtk": round(t_load, 2), "refresh_mart_dtk": round(t_mart, 2),
               "total_dtk": round(total, 2), "throughput_baris_per_dtk": round((len(tr) + len(it)) / total),
               **{f"{n.split(' ')[0]}_ms": round(v, 1) for n, v in lat.items()},
               "ukuran_db_mb": round(size_mb, 1), "memori_puncak_mb": round(peak_mb)}
        rows.append(row)
        print(row)

    out = pd.DataFrame(rows)
    (ROOT / "docs").mkdir(exist_ok=True)
    out.to_csv(ROOT / "docs" / "scale_test_results.csv", index=False)
    print(out.to_string(index=False))


if __name__ == "__main__":
    main()