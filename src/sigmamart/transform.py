"""Transform: raw zone -> clean zone + staging.

Tahapan untuk data CrediBook:
1. parse      : ekspor CrediBook berformat "header nota + baris barang" diubah jadi dua tabel
2. standardize: tanggal berbahasa Indonesia, tipe numerik, nama produk, status bayar
3. missing    : pendapatan/modal kosong diisi dari rincian barang (bila bisa)
4. deduplicate: nota identik (waktu, nilai, isi keranjang) dalam satu ekspor dihapus
5. validate   : aturan R01-R14 -> lolos (clean) atau ditolak (quarantine)
6. enrich     : kategori produk dari master data, natural key, flag jual rugi
"""
from __future__ import annotations

import hashlib
import io
import json
import re
from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import config

BULAN = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "Mei": 5, "Jun": 6, "Jul": 7,
         "Agt": 8, "Agu": 8, "Aug": 8, "Sep": 9, "Okt": 10, "Oct": 10, "Nov": 11, "Des": 12, "Dec": 12}
NAMA_BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus",
              "September", "Oktober", "November", "Desember"]
NAMA_HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]

# rule_id: (nama aturan, tingkat, dimensi kualitas)
RULES = {
    "R01": ("Format waktu transaksi tidak valid", "REJECT", "validity"),
    "R02": ("Pendapatan kosong, diisi dari jumlah subtotal barang", "FIXED", "completeness"),
    "R03": ("Modal kosong, diisi dari harga modal x kuantitas", "FIXED", "completeness"),
    "R04": ("Nota duplikat (waktu, nilai, isi keranjang identik)", "REJECT", "uniqueness"),
    "R05": ("Pendapatan tidak sama dengan jumlah subtotal barang", "REJECT", "consistency"),
    "R06": ("Subtotal barang tidak sama dengan harga jual x kuantitas", "REJECT", "consistency"),
    "R07": ("Harga jual di luar rentang wajar (< Rp100)", "REJECT", "validity"),
    "R08": ("Kuantitas kosong atau <= 0", "REJECT", "validity"),
    "R09": ("Harga jual di bawah harga modal (jual rugi)", "WARN", "validity"),
    "R10": ("Laba tidak sama dengan pendapatan - modal, dihitung ulang", "FIXED", "consistency"),
    "R11": ("Produk belum ada di master kategori, masuk 'Lainnya'", "WARN", "integrity"),
    "R12": ("Nota tanpa rincian barang", "REJECT", "completeness"),
    "R13": ("Tanggal di masa depan", "REJECT", "validity"),
    "R14": ("Status bayar tidak dikenal", "REJECT", "validity"),
}
GATE_RULES = {r for r, v in RULES.items() if v[1] == "REJECT" and r != "R04"}


def _issue(rule, entity, ref, source, detail):
    name, sev, _ = RULES[rule]
    return {"rule_id": rule, "rule_name": name, "severity": sev, "entity": entity,
            "record_ref": ref, "source_file": source, "detail": detail}


# ---------------------------------------------------------------------------
# 1. Parse
# ---------------------------------------------------------------------------
def parse_credibook(data: bytes, source_file: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Pisahkan baris header nota (kolom Tanggal terisi) dan baris barang (Tanggal kosong)."""
    raw = pd.read_excel(io.BytesIO(data), sheet_name=0, dtype={"Tanggal": "string"})
    raw["baris_excel"] = np.arange(len(raw)) + 2            # +2: header Excel di baris 1
    raw["is_header"] = raw["Tanggal"].notna()
    raw["nota_seq"] = raw["is_header"].cumsum()
    head = raw[raw["is_header"]].rename(columns={
        "Tanggal": "tanggal_raw", "Pemasukan": "pendapatan", "Pengeluaran": "modal",
        "Keuntungan": "laba", "Status": "status_bayar", "Catatan": "catatan"})
    head = head[["nota_seq", "baris_excel", "tanggal_raw", "pendapatan", "modal", "laba", "status_bayar", "catatan"]].copy()
    items = raw[~raw["is_header"] & (raw["nota_seq"] > 0)].rename(columns={
        "Nama Produk": "nama_produk_raw", "Harga Modal": "harga_modal", "Harga Satuan": "harga_jual",
        "Kuantitas": "kuantitas", "Subtotal": "subtotal"})
    items = items[["nota_seq", "baris_excel", "nama_produk_raw", "harga_modal", "harga_jual", "kuantitas", "subtotal"]].copy()
    head["source_file"] = items["source_file"] = source_file
    return head.reset_index(drop=True), items.reset_index(drop=True)


# ---------------------------------------------------------------------------
# 2. Standardize
# ---------------------------------------------------------------------------
def parse_tanggal_id(s: pd.Series) -> pd.Series:
    """'31 Des 2024 17:49' -> Timestamp. Nama bulan Indonesia tidak dikenali pandas."""
    parts = s.astype("string").str.strip().str.extract(r"^(\d{1,2})\s+([A-Za-z]{3})\w*\s+(\d{4})\s+(\d{1,2}):(\d{2})$")
    bulan = parts[1].str.title().map(BULAN)
    ok = parts.notna().all(axis=1) & bulan.notna()
    out = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    if ok.any():
        out[ok] = pd.to_datetime(dict(year=parts.loc[ok, 2].astype(int), month=bulan[ok].astype(int),
                                      day=parts.loc[ok, 0].astype(int), hour=parts.loc[ok, 3].astype(int),
                                      minute=parts.loc[ok, 4].astype(int)), errors="coerce")
    return out


def standardize_nama(s: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Kembalikan (nama tampilan, nama kunci). Kunci: huruf kecil, spasi dirapikan."""
    tampil = s.astype("string").fillna("").str.strip().str.replace(r"\s+", " ", regex=True)
    kunci = tampil.str.lower()
    return tampil, kunci


def _nk(*parts) -> str:
    return hashlib.md5("|".join(str(p) for p in parts).encode()).hexdigest()


# ---------------------------------------------------------------------------
# Pipeline transform CrediBook
# ---------------------------------------------------------------------------
def parse_files(files: list[tuple[str, bytes]]) -> tuple[pd.DataFrame, pd.DataFrame]:
    heads, items = [], []
    for name, data in files:
        h, i = parse_credibook(data, name)
        heads.append(h)
        items.append(i)
    return pd.concat(heads, ignore_index=True), pd.concat(items, ignore_index=True)


def transform_credibook(files: list[tuple[str, bytes]] | None = None, kategori_map: pd.DataFrame | None = None,
                        today: date | None = None, parsed: tuple[pd.DataFrame, pd.DataFrame] | None = None) -> dict:
    """files: list (nama_file, isi_bytes) dari raw zone. Kembalikan dict berisi tabel hasil.
    parsed: (header, item) yang sudah di-parse; dipakai uji scalability (kolom opsional 'cabang')."""
    today = today or date.today()
    if kategori_map is None:
        kategori_map = pd.read_csv(config.REFERENCE_DIR / "kategori_produk.csv")
    h, i = parsed if parsed is not None else parse_files(files)
    h, i = h.copy(), i.copy()
    cab_h = h["cabang"].astype(str) + "/" if "cabang" in h else ""
    cab_i = i["cabang"].astype(str) + "/" if "cabang" in i else ""
    # nota_seq hanya unik per file -> kunci gabungan
    h["nota_ref"] = cab_h + h["source_file"] + "#" + h["nota_seq"].astype(str)
    i["nota_ref"] = cab_i + i["source_file"] + "#" + i["nota_seq"].astype(str)
    issues, stats = [], {"nota_mentah": len(h), "item_mentah": len(i), "file": int(h["source_file"].nunique())}

    # --- standardisasi tipe ---
    for c in ["pendapatan", "modal", "laba"]:
        h[c] = pd.to_numeric(h[c], errors="coerce")
    for c in ["harga_modal", "harga_jual", "kuantitas", "subtotal"]:
        i[c] = pd.to_numeric(i[c], errors="coerce")
    h["waktu"] = parse_tanggal_id(h["tanggal_raw"])
    h["status_bayar"] = h["status_bayar"].astype("string").str.strip().str.title()
    i["nama_produk"], i["nama_kunci"] = standardize_nama(i["nama_produk_raw"])
    stats["nama_produk_mentah"] = int(i["nama_produk_raw"].nunique())
    stats["nama_produk_standar"] = int(i["nama_kunci"].nunique())

    reject = pd.Series(False, index=h.index)

    def flag(mask, rule, detail_fn):
        nonlocal reject
        for idx in h.index[mask]:
            r = h.loc[idx]
            issues.append(_issue(rule, "nota", f"baris {r.baris_excel}", r.source_file, detail_fn(r)))
        if RULES[rule][1] == "REJECT":
            reject |= mask

    # R01, R13, R14
    flag(h["waktu"].isna(), "R01", lambda r: f"tanggal='{r.tanggal_raw}'")
    flag(h["waktu"].dt.date > today, "R13", lambda r: f"waktu={r.waktu}")
    flag(~h["status_bayar"].isin(["Lunas", "Belum Lunas"]), "R14", lambda r: f"status='{r.status_bayar}'")

    # rincian barang per nota
    i_bad_qty = i["kuantitas"].isna() | (i["kuantitas"] <= 0)
    i_bad_price = i["harga_jual"].isna() | (i["harga_jual"] < 100)
    i_bad_sub = (i["subtotal"] - i["harga_jual"] * i["kuantitas"]).abs() > 1
    agg = i.groupby("nota_ref").agg(n_item=("kuantitas", "size"), sum_sub=("subtotal", "sum"),
                                    sum_modal=("harga_modal", lambda s: (s * i.loc[s.index, "kuantitas"]).sum()))
    for col, mask in [("bad_qty", i_bad_qty), ("bad_price", i_bad_price), ("bad_sub", i_bad_sub)]:
        agg[col] = mask.groupby(i["nota_ref"]).any()
    h = h.join(agg, on="nota_ref")
    h[["bad_qty", "bad_price", "bad_sub"]] = h[["bad_qty", "bad_price", "bad_sub"]].fillna(False).astype(bool)
    h["n_item"] = h["n_item"].fillna(0).astype(int)

    flag(h["n_item"] == 0, "R12", lambda r: "nota tanpa baris barang")
    flag(h["bad_qty"], "R08", lambda r: "ada barang dengan kuantitas tidak valid")
    flag(h["bad_price"], "R07", lambda r: "ada barang dengan harga jual < Rp100")
    flag(h["bad_sub"], "R06", lambda r: "subtotal != harga x kuantitas")

    # missing value handling (R02, R03)
    m = h["pendapatan"].isna() & (h["n_item"] > 0)
    flag(m, "R02", lambda r: f"diisi {r.sum_sub:.0f}")
    h.loc[m, "pendapatan"] = h.loc[m, "sum_sub"]
    m = h["modal"].isna() & (h["n_item"] > 0)
    flag(m, "R03", lambda r: f"diisi {r.sum_modal:.0f}")
    h.loc[m, "modal"] = h.loc[m, "sum_modal"]

    flag((h["pendapatan"] - h["sum_sub"]).abs() > 1, "R05",
         lambda r: f"header={r.pendapatan:.0f} vs item={r.sum_sub:.0f}")

    # R10: laba selalu dihitung ulang agar konsisten
    laba_baru = h["pendapatan"] - h["modal"]
    flag(((h["laba"] - laba_baru).abs() > 1) | h["laba"].isna(), "R10",
         lambda r: f"laba={r.laba} -> {r.pendapatan - r.modal:.0f}")
    h["laba"] = laba_baru

    # signature keranjang -> natural key & deteksi duplikat (R04)
    sig = (i.assign(s=i["nama_kunci"] + ":" + i["kuantitas"].astype(str) + ":" + i["subtotal"].astype(str))
             .sort_values(["nota_ref", "s"]).groupby("nota_ref")["s"].agg("|".join))
    h["sig"] = h["nota_ref"].map(sig).fillna("")
    cab = h["cabang"].astype(str) if "cabang" in h else pd.Series("", index=h.index)
    h["transaksi_nk"] = [_nk(w, p, s) if not c else _nk(c, w, p, s)
                         for c, w, p, s in zip(cab, h["waktu"], h["pendapatan"], h["sig"])]
    dup = h.duplicated("transaksi_nk", keep="first") & ~reject
    flag(dup, "R04", lambda r: f"identik dengan nota lain pada {r.waktu}")
    stats["duplikat"] = int(dup.sum())

    # R09 jual rugi (peringatan saja, data tetap masuk)
    rugi_item = i["harga_jual"] < i["harga_modal"]
    h["flag_jual_rugi"] = h["nota_ref"].map(rugi_item.groupby(i["nota_ref"]).any()).fillna(False).astype(bool)
    for idx in i.index[rugi_item]:
        r = i.loc[idx]
        issues.append(_issue("R09", "item", f"baris {r.baris_excel}", r.source_file,
                             f"{r.nama_produk}: jual {r.harga_jual:.0f} < modal {r.harga_modal:.0f}"))

    # --- pisahkan clean vs quarantine ---
    clean_h = h[~reject].copy()
    quarantine = h[reject].copy()
    alasan = {}
    for it in issues:
        if it["severity"] == "REJECT" and it["entity"] == "nota":
            alasan.setdefault((it["source_file"], it["record_ref"]), []).append(it["rule_id"])
    quarantine["alasan"] = [",".join(alasan.get((s, f"baris {b}"), [])) for s, b in
                            zip(quarantine["source_file"], quarantine["baris_excel"])]

    clean_i = i[i["nota_ref"].isin(clean_h["nota_ref"])].copy()
    clean_i = clean_i.merge(clean_h[["nota_ref", "transaksi_nk"]], on="nota_ref")
    # enrichment kategori (R11)
    clean_i = clean_i.merge(kategori_map[["nama_kunci", "kategori"]], on="nama_kunci", how="left")
    baru = clean_i.loc[clean_i["kategori"].isna(), ["nama_produk", "source_file"]].drop_duplicates("nama_produk")
    for _, r in baru.iterrows():
        issues.append(_issue("R11", "produk", r.nama_produk, r.source_file, "produk baru tanpa kategori"))
    clean_i["kategori"] = clean_i["kategori"].fillna("Lainnya")
    clean_i = clean_i.sort_values(["transaksi_nk", "nama_kunci", "kuantitas"])
    clean_i["line_no"] = clean_i.groupby("transaksi_nk").cumcount() + 1
    clean_i["item_nk"] = clean_i["transaksi_nk"] + ":" + clean_i["line_no"].astype(str)

    jenis = clean_i.groupby("transaksi_nk")["nama_kunci"].nunique()
    clean_h["jumlah_item"] = clean_h["n_item"].astype(int)
    clean_h["jumlah_jenis"] = clean_h["transaksi_nk"].map(jenis).fillna(0).astype(int)

    stg_transaksi = clean_h[["transaksi_nk", "waktu", "pendapatan", "modal", "laba", "status_bayar",
                             "jumlah_item", "jumlah_jenis", "flag_jual_rugi", "source_file"]].reset_index(drop=True)
    stg_item = clean_i[["item_nk", "transaksi_nk", "nama_kunci", "nama_produk", "kategori", "kuantitas",
                        "harga_modal", "harga_jual", "subtotal"]].reset_index(drop=True)

    issues_df = pd.DataFrame(issues, columns=["rule_id", "rule_name", "severity", "entity", "record_ref",
                                              "source_file", "detail"])
    n_unique = len(h) - stats["duplikat"]
    n_gate = int(issues_df[issues_df["rule_id"].isin(GATE_RULES)]
                 .drop_duplicates(["source_file", "record_ref"]).shape[0]) if not issues_df.empty else 0
    stats.update(nota_bersih=len(stg_transaksi), item_bersih=len(stg_item), nota_karantina=len(quarantine),
                 nota_unik=n_unique, nota_invalid=n_gate,
                 reject_ratio=round(n_gate / max(n_unique, 1), 6))
    summary = build_summary(h, i, issues_df, stats)
    return {"transaksi": stg_transaksi, "item": stg_item, "quarantine": quarantine,
            "issues": issues_df, "summary": summary, "stats": stats}


def build_summary(h, i, issues, stats) -> pd.DataFrame:
    """Ringkasan pass rate per pemeriksaan untuk audit.dq_summary dan dashboard."""
    n_h, n_i = len(h), len(i)
    cnt = issues.groupby("rule_id").size() if not issues.empty else pd.Series(dtype=int)
    rows = []
    for rid, (name, sev, dim) in RULES.items():
        checked = n_i if rid in {"R06", "R07", "R08", "R09"} else n_h
        failed = int(cnt.get(rid, 0))
        if rid == "R11":
            checked = stats["nama_produk_standar"]
        rows.append({"check_name": f"{rid} {name}", "dimension": dim, "checked_rows": checked,
                     "failed_rows": failed, "pass_rate": round(1 - failed / max(checked, 1), 4)})
    # completeness kolom kunci (pada data mentah)
    for col, df in [("tanggal_raw", h), ("pendapatan", h), ("modal", h), ("status_bayar", h),
                    ("nama_produk_raw", i), ("kuantitas", i), ("harga_jual", i), ("harga_modal", i)]:
        miss = int(df[col].isna().sum())
        rows.append({"check_name": f"C-{col} tidak kosong", "dimension": "completeness",
                     "checked_rows": len(df), "failed_rows": miss, "pass_rate": round(1 - miss / max(len(df), 1), 4)})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Cuaca (Open-Meteo): CSV arsip (multi-bagian) dan JSON API -> harian
# ---------------------------------------------------------------------------
def parse_weather_raw(data: bytes, key: str) -> pd.DataFrame:
    cols = ["tanggal", "kode_cuaca", "suhu_rata2", "suhu_min", "suhu_maks", "jam_hujan"]
    if key.endswith(".json"):
        d = json.loads(data).get("daily", {})
        df = pd.DataFrame({"tanggal": pd.to_datetime(d.get("time", [])).date,
                           "kode_cuaca": d.get("weather_code"), "suhu_rata2": d.get("temperature_2m_mean"),
                           "suhu_min": d.get("temperature_2m_min"), "suhu_maks": d.get("temperature_2m_max"),
                           "jam_hujan": d.get("precipitation_hours")})
        return df[cols]
    # CSV unduhan Open-Meteo: blok metadata, blok hourly, blok daily dipisah baris kosong
    blocks = [b for b in re.split(r"\r?\n\s*\r?\n", data.decode("utf-8")) if b.strip()]
    hourly = daily = None
    for b in blocks:
        df = pd.read_csv(io.StringIO(b))
        if "time" not in df.columns:
            continue
        if any("temperature_2m" in c for c in df.columns) and df["time"].astype(str).str.contains("T").any():
            hourly = df
        elif any("weather_code" in c for c in df.columns):
            daily = df
    if daily is None:
        return pd.DataFrame(columns=cols)
    daily = daily.rename(columns=lambda c: c.split(" ")[0])
    out = pd.DataFrame({"tanggal": pd.to_datetime(daily["time"]).dt.date,
                        "kode_cuaca": daily.get("weather_code"),
                        "jam_hujan": daily.get("precipitation_hours")})
    if hourly is not None:
        hourly = hourly.rename(columns=lambda c: c.split(" ")[0])
        hourly["tanggal"] = pd.to_datetime(hourly["time"]).dt.date
        t = hourly.groupby("tanggal")["temperature_2m"].agg(["mean", "min", "max"]).round(2)
        out = out.join(t.rename(columns={"mean": "suhu_rata2", "min": "suhu_min", "max": "suhu_maks"}), on="tanggal")
    for c in cols:
        if c not in out:
            out[c] = np.nan
    return out[cols]


def transform_weather(files: list[tuple[str, bytes]]) -> pd.DataFrame:
    """Gabung semua file cuaca; file yang di-ingest belakangan menimpa tanggal yang sama."""
    frames = []
    for order, (key, data) in enumerate(sorted(files)):
        df = parse_weather_raw(data, key)
        df["sumber"] = "Open-Meteo API" if key.endswith(".json") else "Open-Meteo arsip CSV"
        df["_order"] = order
        frames.append(df)
    if not frames:
        return pd.DataFrame(columns=["tanggal", "kode_cuaca", "suhu_rata2", "suhu_min", "suhu_maks", "jam_hujan", "sumber"])
    w = pd.concat(frames).sort_values("_order").drop_duplicates("tanggal", keep="last").drop(columns="_order")
    w = w.dropna(subset=["tanggal"]).sort_values("tanggal")
    # validasi rentang (range validation): suhu 15-40 C, jam hujan 0-24
    w.loc[~w["suhu_rata2"].between(15, 40), ["suhu_rata2", "suhu_min", "suhu_maks"]] = np.nan
    w.loc[~w["jam_hujan"].between(0, 24), "jam_hujan"] = np.nan
    w["kode_cuaca"] = w["kode_cuaca"].astype("Int64")
    return w.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Kalender (dim_tanggal) dengan hari libur dan jendela Idul Fitri
# ---------------------------------------------------------------------------
def build_calendar(start: date, end: date, libur: pd.DataFrame) -> pd.DataFrame:
    libur = libur.copy()
    libur["tanggal"] = pd.to_datetime(libur["tanggal"]).dt.date
    libur = libur.drop_duplicates("tanggal")
    days = pd.date_range(start, end, freq="D")
    cal = pd.DataFrame({"tanggal": days.date})
    cal["tanggal_key"] = days.strftime("%Y%m%d").astype(int)
    cal["hari_ke"] = days.dayofweek + 1
    cal["hari"] = [NAMA_HARI[d] for d in days.dayofweek]
    cal["minggu_iso"] = days.isocalendar().week.to_numpy()
    cal["bulan"] = days.month
    cal["nama_bulan"] = [NAMA_BULAN[m - 1] for m in days.month]
    cal["kuartal"] = days.quarter
    cal["tahun"] = days.year
    cal["akhir_pekan"] = cal["hari_ke"] >= 6
    cal = cal.merge(libur[["tanggal", "nama_libur", "jenis_libur"]], on="tanggal", how="left")
    cal["is_libur"] = cal["nama_libur"].notna()
    cal["jenis_libur"] = cal["jenis_libur"].fillna("Hari Biasa")
    # hari pertama Idul Fitri tiap tahun -> offset -7..+3
    eid = libur[libur["nama_libur"].str.contains("Idul Fitri", case=False) &
                libur["jenis_libur"].eq("Libur Nasional")].groupby(
        pd.to_datetime(libur["tanggal"]).dt.year)["tanggal"].min()
    off = pd.Series(pd.NA, index=cal.index, dtype="Int64")
    for d0 in eid:
        delta = pd.Series([(d - d0).days for d in cal["tanggal"]], index=cal.index)
        off = off.mask(delta.between(-7, 3), delta)
    cal["hari_ke_idul_fitri"] = off
    return cal[["tanggal_key", "tanggal", "hari", "hari_ke", "minggu_iso", "bulan", "nama_bulan", "kuartal",
                "tahun", "akhir_pekan", "is_libur", "nama_libur", "jenis_libur", "hari_ke_idul_fitri"]]