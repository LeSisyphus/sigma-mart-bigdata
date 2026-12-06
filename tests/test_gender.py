"""Unit test perhitungan estimasi gender (tanpa database/data lake)."""
import pandas as pd
import pytest

from sigmamart.gender import build_ref, proporsi_gats, proporsi_transaksi

GATS = pd.DataFrame({"jenis_kelamin": ["laki-laki", "perempuan"],
                     "prevalensi_perokok_pct": [64.7, 2.3], "n_responden_total": [9156, 9156]})


def _istanbul():
    # 4 baris F&B (3 perempuan), 2 baris Cosmetics (1 perempuan), 1 gender tidak valid
    return pd.DataFrame({
        "gender": ["Female", "Female", "female ", "Male", "Female", "Male", "?"],
        "category": ["Food & Beverage"] * 4 + ["Cosmetics"] * 2 + ["Food & Beverage"],
    })


def _myanmar():
    # nama kolom berbeda: Gender, Product line
    return pd.DataFrame({"Gender": ["Female", "Male", "Male", "Male"],
                         "Product line": ["Food and beverages"] * 4})


def _peta(rows):
    return pd.DataFrame(rows, columns=["nama_kategori", "skenario", "sumber_acuan", "kategori_acuan"])


def test_proporsi_transaksi_istanbul():
    out, st = proporsi_transaksi(_istanbul(), "customer_shopping")
    p = out.set_index("kategori_acuan")["porsi_perempuan"]
    assert p["Food & Beverage"] == pytest.approx(0.75)
    assert p["Cosmetics"] == pytest.approx(0.5)
    assert st == {"baris": 7, "gender_tidak_valid": 1}


def test_proporsi_transaksi_myanmar_kolom_berbeda():
    out, _ = proporsi_transaksi(_myanmar(), "supermarket_sales")
    assert out["porsi_perempuan"].iloc[0] == pytest.approx(0.25)


def test_proporsi_gats():
    out = proporsi_gats(GATS)
    assert out["porsi_perempuan"].iloc[0] == pytest.approx(2.3 / 67.0)   # = 3,4%


def test_build_ref_dua_skenario():
    peta = _peta([["Beras", "Istanbul", "customer_shopping", "Food & Beverage"],
                  ["Beras", "Myanmar", "supermarket_sales", "Food and beverages"],
                  ["Rokok", "Istanbul", "gats", "Perokok dewasa"],
                  ["Rokok", "Myanmar", "gats", "Perokok dewasa"],
                  ["Obat", "Istanbul", "tidak_ada", None]])
    ref, _ = build_ref({"customer_shopping": _istanbul(), "supermarket_sales": _myanmar()}, GATS, peta)
    r = ref.set_index(["nama_kategori", "skenario"])
    assert r.loc[("Beras", "Istanbul"), "porsi_perempuan"] == pytest.approx(0.75)
    assert r.loc[("Beras", "Myanmar"), "porsi_perempuan"] == pytest.approx(0.25)
    assert r.loc[("Rokok", "Myanmar"), "porsi_laki"] == pytest.approx(1 - round(2.3 / 67.0, 4))
    assert pd.isna(r.loc[("Obat", "Istanbul"), "porsi_perempuan"])


def test_build_ref_peta_salah_ditolak():
    peta = _peta([["Beras", "Istanbul", "customer_shopping", "Groceries"]])   # tidak ada di dataset acuan
    with pytest.raises(ValueError, match="tidak ditemukan"):
        build_ref({"customer_shopping": _istanbul()}, GATS, peta)