"""Analisis tambahan: estimasi komposisi gender pembeli per kategori (opsi A, tingkat agregat).

CrediBook tidak mencatat identitas pembeli, jadi gender TIDAK diketahui per transaksi.
Modul ini memakai tiga dataset acuan buatan pihak lain:
  - Customer Shopping Dataset (Kaggle, mal di Istanbul)   -> skenario "Istanbul"
  - Supermarket Sales (Kaggle, supermarket di Myanmar)      -> skenario "Myanmar"
  - GATS Indonesia 2021 (WHO & Kemenkes): prevalensi perokok -> kategori Rokok di kedua skenario
Porsi perempuan per kategori acuan dikalikan ke omzet kategori Sigma Mart yang sepadan
(peta di data/reference/peta_gender_kategori.csv). Dua skenario dibandingkan sebagai rentang estimasi.

Hasilnya ESTIMASI berbasis acuan luar, bukan catatan kasir, dan tidak dipakai sebagai fitur model ML.
"""
from __future__ import annotations

import io

import pandas as pd

from . import config
from .audit import log, task_log
from .db import get_db, lit
from .lake import get_lake, write_table

# sumber acuan -> (kolom gender, kolom kategori) pada file aslinya
SUMBER_TRANSAKSI = {
    "customer_shopping": ("gender", "category"),
    "supermarket_sales": ("Gender", "Product line"),
}
GENDER_VALID = {"female", "male"}
SUMBER_TANPA_ACUAN = "tidak_ada"


# ----------------------------------------------------------------- perhitungan murni (diuji di tests/)
def proporsi_transaksi(df: pd.DataFrame, sumber: str) -> tuple[pd.DataFrame, dict]:
    """Porsi perempuan per kategori pada dataset transaksi acuan (dihitung per baris/invoice)."""
    kol_g, kol_k = SUMBER_TRANSAKSI[sumber]
    hilang = {kol_g, kol_k} - set(df.columns)
    if hilang:
        raise ValueError(f"Kolom {sumber} tidak lengkap, hilang: {sorted(hilang)}")
    g = df[kol_g].astype(str).str.strip().str.lower()
    valid = g.isin(GENDER_VALID)
    d = pd.DataFrame({"kategori_acuan": df.loc[valid, kol_k].astype(str).str.strip(),
                      "perempuan": (g[valid] == "female").astype(int)})
    out = (d.groupby("kategori_acuan")
             .agg(n_acuan=("perempuan", "size"), n_perempuan=("perempuan", "sum"))
             .reset_index())
    out["porsi_perempuan"] = out["n_perempuan"] / out["n_acuan"]
    out["sumber_acuan"] = sumber
    stats = {"baris": len(df), "gender_tidak_valid": int((~valid).sum())}
    return out[["sumber_acuan", "kategori_acuan", "n_acuan", "porsi_perempuan"]], stats


def proporsi_gats(gats: pd.DataFrame) -> pd.DataFrame:
    """Porsi perempuan di antara perokok = P_perempuan / (P_perempuan + P_laki).

    Anggapan: jumlah penduduk dewasa laki-laki dan perempuan kira-kira seimbang.
    """
    hilang = {"jenis_kelamin", "prevalensi_perokok_pct", "n_responden_total"} - set(gats.columns)
    if hilang:
        raise ValueError(f"Kolom GATS tidak lengkap, hilang: {sorted(hilang)}")
    p = gats.assign(jk=gats["jenis_kelamin"].astype(str).str.strip().str.lower()).set_index("jk")
    pf = float(p.loc["perempuan", "prevalensi_perokok_pct"])
    pm = float(p.loc["laki-laki", "prevalensi_perokok_pct"])
    return pd.DataFrame([{"sumber_acuan": "gats", "kategori_acuan": "Perokok dewasa",
                          "n_acuan": int(p["n_responden_total"].iloc[0]),
                          "porsi_perempuan": pf / (pf + pm)}])


def build_ref(transaksi: dict[str, pd.DataFrame], gats: pd.DataFrame,
              peta: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Gabungkan porsi acuan dengan peta -> satu baris per (kategori Sigma Mart, skenario)."""
    bagian, stats = [proporsi_gats(gats)], {}
    for sumber, df in transaksi.items():
        prop, stats[sumber] = proporsi_transaksi(df, sumber)
        bagian.append(prop)
    acuan = pd.concat(bagian, ignore_index=True)

    peta = peta.copy()
    peta["kategori_acuan"] = peta["kategori_acuan"].fillna("").astype(str).str.strip()
    ref = peta.merge(acuan, on=["sumber_acuan", "kategori_acuan"], how="left")

    # peta menunjuk kategori acuan yang tidak ada di dataset = kesalahan konfigurasi, hentikan
    rusak = ref[(ref["sumber_acuan"] != SUMBER_TANPA_ACUAN) & ref["porsi_perempuan"].isna()]
    if not rusak.empty:
        raise ValueError("Kategori acuan tidak ditemukan di dataset: "
                         + ", ".join(rusak["sumber_acuan"] + ":" + rusak["kategori_acuan"]))
    if ref.duplicated(["nama_kategori", "skenario"]).any():
        raise ValueError("Peta punya baris ganda untuk kategori + skenario yang sama")

    ref["porsi_perempuan"] = ref["porsi_perempuan"].round(4)
    ref["porsi_laki"] = (1 - ref["porsi_perempuan"]).round(4)
    ref["kategori_acuan"] = ref["kategori_acuan"].replace("", None)
    ref["n_acuan"] = ref["n_acuan"].astype("Int64")
    cols = ["nama_kategori", "skenario", "sumber_acuan", "kategori_acuan", "n_acuan",
            "porsi_perempuan", "porsi_laki"]
    return ref[cols], stats


# ----------------------------------------------------------------- tahap pipeline
def _latest(prefix: str) -> str | None:
    keys = get_lake().list(prefix)
    return keys[-1] if keys else None


def run(batch_id: str) -> dict:
    """raw zone -> hitung porsi -> clean/curated -> dwh.ref_gender_kategori -> refresh mart."""
    lake, db = get_lake(), get_db()
    with task_log(batch_id, "estimasi_gender") as stat:
        keys = {s: _latest(f"raw/{s}/") for s in [*SUMBER_TRANSAKSI, "gats"]}
        hilang = [s for s, k in keys.items() if not k]
        if hilang:
            stat["status"] = "SKIPPED"
            stat["message"] = f"Dataset acuan gender belum ada di raw zone: {', '.join(hilang)}"
            log.warning(stat["message"])
            return {"skipped": True}

        transaksi = {s: pd.read_csv(io.BytesIO(lake.get(keys[s]))) for s in SUMBER_TRANSAKSI}
        gats = pd.read_csv(io.BytesIO(lake.get(keys["gats"])))
        peta = pd.read_csv(config.REFERENCE_DIR / "peta_gender_kategori.csv")
        ref, st = build_ref(transaksi, gats, peta)

        for s, df in transaksi.items():
            write_table(f"clean/gender/acuan_{s}", proporsi_transaksi(df, s)[0])
        write_table("curated/gender/ref_gender_kategori", ref)

        db.execute("TRUNCATE dwh.ref_gender_kategori")
        db.copy_df("dwh.ref_gender_kategori", ref.assign(batch_id=batch_id))
        db.execute("REFRESH MATERIALIZED VIEW mart.mv_estimasi_gender_bulanan")

        # pemeriksaan kualitas: gender acuan valid & tiap kategori Sigma Mart punya peta di tiap skenario
        kat_dwh = set(db.query_df("SELECT nama_kategori FROM dwh.dim_kategori")["nama_kategori"])
        skenario = sorted(ref["skenario"].unique())
        pasangan = {(k, s) for k in kat_dwh for s in skenario}
        tanpa_peta = sorted(pasangan - set(zip(ref["nama_kategori"], ref["skenario"])))
        baris = sum(v["baris"] for v in st.values())
        invalid = sum(v["gender_tidak_valid"] for v in st.values())
        checks = pd.DataFrame([
            {"check_name": "G1 gender acuan valid (female/male)", "dimension": "validity",
             "checked_rows": baris, "failed_rows": invalid},
            {"check_name": "G2 kategori Sigma Mart punya peta acuan", "dimension": "completeness",
             "checked_rows": max(len(pasangan), 1), "failed_rows": len(tanpa_peta)},
        ])
        checks["pass_rate"] = 1 - checks["failed_rows"] / checks["checked_rows"]
        db.execute(f"DELETE FROM audit.dq_summary WHERE batch_id={lit(batch_id)} AND check_name LIKE 'G%'")
        db.copy_df("audit.dq_summary", checks.assign(batch_id=batch_id)[
            ["batch_id", "check_name", "dimension", "checked_rows", "failed_rows", "pass_rate"]])

        stat["rows_in"], stat["rows_out"], stat["rows_rejected"] = baris, len(ref), invalid
        terpetakan = int((ref["sumber_acuan"] != SUMBER_TANPA_ACUAN).sum())
        stat["message"] = f"{len(skenario)} skenario; {terpetakan}/{len(ref)} pasangan kategori-skenario diestimasi"
        if tanpa_peta:
            stat["status"] = "WARNING"
            stat["message"] += "; tanpa baris peta: " + ", ".join(f"{k} ({s})" for k, s in tanpa_peta)
    return {"skipped": False, "skenario": skenario, "baris_ref": len(ref), "terpetakan": terpetakan}