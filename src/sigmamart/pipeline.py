"""Fungsi tahap pipeline. Dipanggil oleh Airflow DAG maupun CLI (scripts/run_pipeline.py).

Alur: ingest -> (raw zone) -> transform + staging -> quality gate -> load DWH
      -> refresh data mart + export curated -> validasi pasca-load
"""
from __future__ import annotations

import io
from datetime import date, datetime, timedelta

import pandas as pd

from . import config
from .audit import log, task_log, write_issues, write_summary
from .db import get_db, lit
from .lake import get_lake, write_table
from .transform import build_calendar, transform_credibook, transform_weather


class QualityGateError(Exception):
    """Dilempar bila data gagal quality gate; load ke DWH dibatalkan."""


def new_batch_id(prefix: str = "manual") -> str:
    return f"{prefix}_{datetime.now():%Y%m%dT%H%M%S}"


# ---------------------------------------------------------------------------
def init_db() -> None:
    import os
    db = get_db()
    for f in ["01_schema.sql", "02_seed_dimensions.sql", "04_marts.sql", "05_roles.sql", "06_gender.sql"]:
        db.execute_script(config.SQL_DIR / f)
        log.info("Menjalankan %s", f)
    # akun login dashboard (hanya baca mart/ml); password dari .env, tidak ditulis di repository
    user, pwd = os.getenv("DASHBOARD_DB_USER", "dashboard"), os.getenv("DASHBOARD_DB_PASSWORD")
    if pwd:
        db.execute(f"""DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {lit(user)}) THEN
                CREATE ROLE {user} LOGIN PASSWORD {lit(pwd)} IN ROLE mart_reader;
            ELSE
                ALTER ROLE {user} WITH LOGIN PASSWORD {lit(pwd)};
            END IF; END $$;""")


# ---------------------------------------------------------------------------
def transform_and_stage(batch_id: str, credibook_keys: list[str] | None = None, full: bool = False) -> dict:
    """credibook_keys=None & full=True -> proses ulang seluruh raw zone (reprocessing)."""
    lake, db = get_lake(), get_db()
    if full or credibook_keys is None:
        credibook_keys = lake.list("raw/credibook/")
    if not credibook_keys:
        log.info("Tidak ada file CrediBook baru, transform dilewati.")
        with task_log(batch_id, "transform_stage") as stat:
            stat["status"], stat["message"] = "SKIPPED", "tidak ada file baru"
        return {"skipped": True, "reject_ratio": 0.0}

    with task_log(batch_id, "transform_stage") as stat:
        files = [(k.rsplit("/", 1)[1], lake.get(k)) for k in credibook_keys]
        res = transform_credibook(files)
        st = res["stats"]
        stat["rows_in"], stat["rows_out"], stat["rows_rejected"] = st["nota_mentah"], st["nota_bersih"], st["nota_karantina"]

        # clean zone (silver) + quarantine zone
        write_table(f"clean/credibook/transaksi/batch_id={batch_id}/part-0", res["transaksi"])
        write_table(f"clean/credibook/item/batch_id={batch_id}/part-0", res["item"])
        if not res["quarantine"].empty:
            q = res["quarantine"][["source_file", "baris_excel", "tanggal_raw", "pendapatan", "modal", "alasan"]]
            write_table(f"quarantine/credibook/batch_id={batch_id}/rejected", q)
        write_issues(batch_id, res["issues"])
        write_summary(batch_id, res["summary"])

        # cuaca: gabung semua file raw (arsip CSV + respons API)
        w_files = [(k, lake.get(k)) for k in lake.list("raw/open_meteo/")]
        cuaca = transform_weather(w_files)
        write_table("clean/open_meteo/cuaca_harian", cuaca)

        # kalender: rentang data + 45 hari ke depan (untuk forecast)
        libur_keys = lake.list("raw/hari_libur/")
        libur = _baca_libur(lake.get(libur_keys[-1])) if libur_keys else \
            pd.DataFrame(columns=["tanggal", "nama_libur", "jenis_libur"])
        start = min(res["transaksi"]["waktu"].min().date(), _dwh_min_date() or date.max)
        end = max(res["transaksi"]["waktu"].max().date(), _dwh_max_date() or date.min) + timedelta(days=45)
        kalender = build_calendar(start, end, libur)
        write_table("clean/kalender/dim_tanggal", kalender)

        # staging
        db.execute("TRUNCATE stg.transaksi, stg.item, stg.cuaca_harian, stg.kalender")
        db.copy_df("stg.transaksi", res["transaksi"].assign(batch_id=batch_id))
        db.copy_df("stg.item", res["item"].assign(batch_id=batch_id))
        c = cuaca[(cuaca["tanggal"] >= start) & (cuaca["tanggal"] <= end)]
        db.copy_df("stg.cuaca_harian", c.assign(batch_id=batch_id))
        db.copy_df("stg.kalender", kalender)
        stat["message"] = (f"{st['file']} file; {st['duplikat']} duplikat; {st['nota_invalid']} invalid; "
                           f"nama produk {st['nama_produk_mentah']}->{st['nama_produk_standar']}")
    return {"skipped": False, **{k: (float(v) if isinstance(v, float) else int(v)) for k, v in st.items()}}


def _baca_libur(isi: bytes) -> pd.DataFrame:
    """Baca CSV hari libur apa adanya dari raw zone, lalu samakan formatnya.

    Menangani dua versi file: pemisah koma atau titik koma, dan nama kolom huruf kecil
    (tanggal, nama_libur, jenis_libur) atau versi UTS (Tanggal, Keterangan, Jenis Libur).
    """
    baris1 = isi.split(b"\n", 1)[0]
    sep = ";" if baris1.count(b";") > baris1.count(b",") else ","
    df = pd.read_csv(io.BytesIO(isi), sep=sep, encoding="utf-8-sig")   # utf-8-sig: buang tanda BOM di awal file
    df.columns = [c.strip() for c in df.columns]
    df = df.rename(columns={"Tanggal": "tanggal", "Keterangan": "nama_libur", "Jenis Libur": "jenis_libur"})
    hilang = {"tanggal", "nama_libur", "jenis_libur"} - set(df.columns)
    if hilang:
        raise ValueError(f"CSV hari libur tidak punya kolom: {sorted(hilang)}")
    return df[["tanggal", "nama_libur", "jenis_libur"]]


def _dwh_min_date():
    v = get_db().scalar("SELECT min(waktu)::date FROM dwh.fact_transaksi")
    return pd.to_datetime(v).date() if v is not None and not pd.isna(v) else None


def _dwh_max_date():
    v = get_db().scalar("SELECT max(waktu)::date FROM dwh.fact_transaksi")
    return pd.to_datetime(v).date() if v is not None and not pd.isna(v) else None


# ---------------------------------------------------------------------------
def quality_gate(batch_id: str, stats: dict) -> dict:
    """Data tidak boleh masuk DWH bila rasio nota invalid > ambang atau ada pelanggaran kritis."""
    db = get_db()
    with task_log(batch_id, "quality_gate") as stat:
        if stats.get("skipped"):
            stat["status"] = "SKIPPED"
            return {"passed": True, "skipped": True}
        ratio = float(stats["reject_ratio"])
        orphan = int(db.scalar("SELECT count(*) FROM stg.item i LEFT JOIN stg.transaksi t USING (transaksi_nk) "
                               "WHERE t.transaksi_nk IS NULL"))
        no_cal = int(db.scalar("SELECT count(*) FROM stg.transaksi t LEFT JOIN stg.kalender k "
                               "ON k.tanggal = t.waktu::date WHERE k.tanggal IS NULL"))
        stat["rows_in"], stat["rows_rejected"] = stats["nota_unik"], stats["nota_invalid"]
        stat["message"] = (f"rasio invalid {ratio:.4%} (ambang {config.QUALITY_REJECT_THRESHOLD:.0%}); "
                           f"item yatim {orphan}; tanggal tanpa kalender {no_cal}")
        if ratio > config.QUALITY_REJECT_THRESHOLD or orphan or no_cal:
            raise QualityGateError(stat["message"])
    return {"passed": True, "reject_ratio": ratio}


# ---------------------------------------------------------------------------
def load_dwh(batch_id: str) -> dict:
    db = get_db()
    with task_log(batch_id, "load_dwh") as stat:
        stat["rows_in"] = int(db.scalar("SELECT count(*) FROM stg.transaksi"))
        db.execute_script(config.SQL_DIR / "03_load_dwh.sql", batch_id=batch_id)
        stat["rows_out"] = int(db.scalar(f"SELECT count(*) FROM dwh.fact_transaksi WHERE batch_id={lit(batch_id)}"))
    return {"loaded": stat["rows_out"]}


def refresh_marts(batch_id: str) -> dict:
    db = get_db()
    with task_log(batch_id, "refresh_marts") as stat:
        for mv in ["mv_penjualan_harian", "mv_kategori_bulanan", "mv_produk_bulanan", "mv_jam_hari"]:
            db.execute(f"REFRESH MATERIALIZED VIEW mart.{mv}")
        harian = db.query_df("SELECT * FROM mart.mv_penjualan_harian ORDER BY tanggal")
        write_table(f"curated/mart/penjualan_harian/snapshot={date.today():%Y-%m-%d}", harian)
        stat["rows_out"] = len(harian)
    return {"days": len(harian)}


def validate_dwh(batch_id: str) -> pd.DataFrame:
    """Validasi pasca-load: integritas referensial dan rekonsiliasi angka (query validation)."""
    db = get_db()
    checks = {
        "V1 item tanpa transaksi (FK)": "SELECT count(*) FROM dwh.fact_item_penjualan f LEFT JOIN dwh.fact_transaksi t USING (transaksi_key) WHERE t.transaksi_key IS NULL",
        "V2 item tanpa produk (FK)": "SELECT count(*) FROM dwh.fact_item_penjualan f LEFT JOIN dwh.dim_produk p USING (produk_key) WHERE p.produk_key IS NULL",
        "V3 transaksi tanpa tanggal (FK)": "SELECT count(*) FROM dwh.fact_transaksi f LEFT JOIN dwh.dim_tanggal d USING (tanggal_key) WHERE d.tanggal_key IS NULL",
        "V4 pendapatan != jumlah subtotal item": "SELECT count(*) FROM (SELECT t.transaksi_key FROM dwh.fact_transaksi t JOIN dwh.fact_item_penjualan i USING (transaksi_key) GROUP BY t.transaksi_key, t.pendapatan HAVING abs(t.pendapatan - sum(i.subtotal)) > 1) x",
        "V5 omzet agregat kategori != fakta item": "SELECT CASE WHEN abs((SELECT sum(omzet) FROM dwh.fact_penjualan_harian_kategori) - (SELECT sum(subtotal) FROM dwh.fact_item_penjualan)) > 1 THEN 1 ELSE 0 END",
        "V6 transaksi_nk duplikat": "SELECT count(*) - count(DISTINCT transaksi_nk) FROM dwh.fact_transaksi",
    }
    rows = []
    with task_log(batch_id, "validate_dwh") as stat:
        for name, q in checks.items():
            failed = int(db.scalar(q))
            rows.append({"check_name": name, "dimension": "integrity", "checked_rows": 1, "failed_rows": failed,
                         "pass_rate": 1.0 if failed == 0 else 0.0})
        df = pd.DataFrame(rows)
        db.execute(f"DELETE FROM audit.dq_summary WHERE batch_id={lit(batch_id)} AND check_name LIKE 'V%'")
        db.copy_df("audit.dq_summary", df.assign(batch_id=batch_id)[
            ["batch_id", "check_name", "dimension", "checked_rows", "failed_rows", "pass_rate"]])
        stat["rows_rejected"] = int((df["failed_rows"] > 0).sum())
        if stat["rows_rejected"]:
            raise QualityGateError("Validasi pasca-load gagal: " + ", ".join(df.loc[df.failed_rows > 0, "check_name"]))
    return df