"""Unit test aturan transform & data quality (jalankan: pytest -q)."""
import io
import sys
from datetime import date
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from sigmamart.transform import build_calendar, parse_tanggal_id, transform_credibook  # noqa: E402

KAT = pd.DataFrame({"nama_kunci": ["indomie goreng", "telur ayam"], "kategori": ["Mi Instan", "Telur"]})


def _xlsx(rows):
    cols = ["Tanggal", "Pemasukan", "Pengeluaran", "Keuntungan", "Pelanggan", "Kategori", "Pembayaran", "Status",
            "Diskon", "Nama Produk", "Harga Modal", "Harga Satuan", "Kuantitas", "Subtotal", "Catatan", "Foto"]
    buf = io.BytesIO()
    pd.DataFrame(rows, columns=cols).to_excel(buf, index=False, sheet_name="Transaksi")
    return buf.getvalue()


def nota(t, total, modal, items, status="Lunas"):
    rows = [[t, total, modal, total - (modal or 0), None, "Bisnis", None, status, 0, "Daftar Produk:",
             None, None, None, total, None, None]]
    for nama, hm, hj, q in items:
        rows.append([None] * 9 + [nama, hm, hj, q, hj * q, None, None])
    return rows


def test_tanggal_bulan_indonesia():
    s = parse_tanggal_id(pd.Series(["31 Des 2024 17:49", "5 Agt 2025 08:01", "1 Mei 2026 23:59", "salah"]))
    assert s.iloc[0] == pd.Timestamp("2024-12-31 17:49")
    assert s.iloc[1].month == 8 and s.iloc[2].month == 5
    assert pd.isna(s.iloc[3])


def test_duplikat_dan_missing_value():
    rows = (nota("1 Jan 2026 10:00", 6000, 5000, [("Indomie Goreng", 2500, 3000, 2)])
            + nota("1 Jan 2026 10:00", 6000, 5000, [("Indomie Goreng", 2500, 3000, 2)])     # duplikat
            + nota("1 Jan 2026 11:00", 4000, None, [("Telur  Ayam ", 1500, 2000, 2)])        # modal kosong
            + nota("1 Jan 2026 12:00", 25, None, []))                                       # tanpa barang
    r = transform_credibook([("uji.xlsx", _xlsx(rows))], KAT, today=date(2026, 2, 1))
    assert len(r["transaksi"]) == 2
    rules = set(r["issues"]["rule_id"])
    assert {"R04", "R03", "R12"} <= rules
    assert r["transaksi"].loc[r["transaksi"]["pendapatan"] == 4000, "modal"].iloc[0] == 3000   # diisi dari item
    assert set(r["item"]["kategori"]) == {"Mi Instan", "Telur"}                                # nama distandarkan


def test_rekonsiliasi_header_item_ditolak():
    rows = nota("2 Jan 2026 09:00", 9999, 2500, [("Indomie Goreng", 2500, 3000, 1)])
    r = transform_credibook([("uji.xlsx", _xlsx(rows))], KAT, today=date(2026, 2, 1))
    assert r["transaksi"].empty and "R05" in set(r["issues"]["rule_id"])


def test_kalender_idul_fitri():
    lib = pd.DataFrame({"tanggal": ["2026-03-21", "2026-03-22"], "nama_libur": ["Idul Fitri 1447 Hijriah"] * 2,
                        "jenis_libur": ["Libur Nasional"] * 2})
    cal = build_calendar(date(2026, 3, 10), date(2026, 3, 31), lib)
    off = cal.set_index("tanggal")["hari_ke_idul_fitri"]
    assert off[date(2026, 3, 21)] == 0 and off[date(2026, 3, 18)] == -3 and pd.isna(off[date(2026, 3, 30)])