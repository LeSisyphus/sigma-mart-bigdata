"""Machine learning: forecasting jumlah transaksi harian 7 hari ke depan.

Data diambil dari data mart (mart.mv_penjualan_harian), bukan dari file mentah.
Eksperimen:  baseline -> model internal -> model + fitur eksternal -> tuning -> model terpilih.
Target dimodelkan sebagai indeks terhadap level 4 minggu terakhir (lihat build_features).
"""
from __future__ import annotations

import io
import json
import pickle
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.inspection import permutation_importance
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

from .audit import log, task_log
from .db import get_db, lit
from .lake import get_lake

TARGET = "jumlah_transaksi"
VAL_START = pd.Timestamp("2025-07-01")
TEST_START = pd.Timestamp("2026-01-01")
HORIZON = 7

DOW = [f"hari_{k}" for k in range(1, 8)]                       # one-hot hari (Senin..Minggu)
FEAT_INTERNAL = DOW + ["rasio_lag7", "rasio_lag14", "rasio_rata2_7"]
FEAT_LIBUR = ["is_libur", "is_cuti_bersama", "lebaran_min7_4", "lebaran_min3_1", "lebaran_h0", "lebaran_plus1_3"]
FEAT_CUACA = ["jam_hujan", "suhu_rata2"]


def load_daily() -> pd.DataFrame:
    """Data harian dari mart + kalender masa depan dari dim_tanggal."""
    db = get_db()
    hist = db.query_df("SELECT tanggal, hari_ke, akhir_pekan, bulan, jenis_libur, is_libur, hari_ke_idul_fitri, "
                       "jumlah_transaksi, omzet, jam_hujan, suhu_rata2 FROM mart.mv_penjualan_harian ORDER BY tanggal")
    last = pd.to_datetime(hist["tanggal"]).max()
    fut = db.query_df("SELECT tanggal, hari_ke, akhir_pekan, bulan, jenis_libur, is_libur, hari_ke_idul_fitri "
                      f"FROM dwh.dim_tanggal WHERE tanggal > {lit(last.date().isoformat())} "
                      f"AND tanggal <= {lit((last + timedelta(days=HORIZON)).date().isoformat())} ORDER BY tanggal")
    df = pd.concat([hist, fut], ignore_index=True)
    df["tanggal"] = pd.to_datetime(df["tanggal"])
    return df


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """Feature engineering. Semua lag >= 7 hari sehingga bisa meramal 7 hari ke depan tanpa rekursi."""
    d = df.sort_values("tanggal").reset_index(drop=True).copy()
    for c in ["akhir_pekan", "is_libur"]:
        d[c] = d[c].astype(str).str.lower().isin(["true", "t", "1"]).astype(int)
    y = d[TARGET].astype(float)
    d["tren"] = (d["tanggal"] - d["tanggal"].min()).dt.days
    d["lag_7"] = y.shift(7)
    d["lag_14"] = y.shift(14)
    d["rata2_7_lag7"] = y.shift(7).rolling(7, min_periods=5).mean()
    d["rata2_28_lag7"] = y.shift(7).rolling(28, min_periods=20).mean()
    # level = rata-rata 28 hari yang berakhir 7 hari lalu. Model memprediksi INDEKS = y / level,
    # sehingga tren turun-naik jumlah pembeli tidak perlu diekstrapolasi oleh model.
    d["level"] = d["rata2_28_lag7"]
    d["rasio_lag7"] = d["lag_7"] / d["level"]
    d["rasio_lag14"] = d["lag_14"] / d["level"]
    d["rasio_rata2_7"] = d["rata2_7_lag7"] / d["level"]
    d["indeks"] = y / d["level"]
    for k in range(1, 8):
        d[f"hari_{k}"] = (d["hari_ke"] == k).astype(int)
    d["is_cuti_bersama"] = (d["jenis_libur"] == "Cuti Bersama").astype(int)
    off = pd.to_numeric(d["hari_ke_idul_fitri"], errors="coerce")
    d["lebaran_min7_4"] = off.between(-7, -4).astype(int)
    d["lebaran_min3_1"] = off.between(-3, -1).astype(int)
    d["lebaran_h0"] = (off == 0).astype(int)
    d["lebaran_plus1_3"] = off.between(1, 3).astype(int)
    # cuaca kosong diisi median bulanan (missing value handling) dan ditandai
    for c in FEAT_CUACA:
        d[c] = pd.to_numeric(d[c], errors="coerce")
        d[c] = d[c].fillna(d.groupby("bulan")[c].transform("median"))
    return d


def _metrics(y, p) -> dict:
    y, p = np.asarray(y, float), np.asarray(p, float)
    nz = y > 0
    return {"mae": mean_absolute_error(y, p), "rmse": float(np.sqrt(mean_squared_error(y, p))),
            "mape": float(np.mean(np.abs((y[nz] - p[nz]) / y[nz])) * 100), "r2": r2_score(y, p)}


def _candidates() -> dict:
    rf = dict(n_estimators=500, min_samples_leaf=10, max_features=0.5, random_state=42, n_jobs=-1)
    hgb = dict(max_iter=200, learning_rate=0.03, max_leaf_nodes=7, min_samples_leaf=30, random_state=42)
    I, L, C = FEAT_INTERNAL, FEAT_INTERNAL + FEAT_LIBUR, FEAT_INTERNAL + FEAT_LIBUR + FEAT_CUACA
    return {
        "B1 Seasonal Naive (t-7)": ("baseline", None, None),
        "B2 Rata-rata 4 minggu": ("baseline", None, None),
        "M1 Ridge": ("internal", I, Ridge(alpha=1.0)),
        "M2 Random Forest": ("internal", I, RandomForestRegressor(**rf)),
        "M3 Gradient Boosting": ("internal", I, HistGradientBoostingRegressor(**hgb)),
        "M4 Ridge + libur": ("internal+libur", L, Ridge(alpha=1.0)),
        "M5 Random Forest + libur": ("internal+libur", L, RandomForestRegressor(**rf)),
        "M6 Gradient Boosting + libur": ("internal+libur", L, HistGradientBoostingRegressor(**hgb)),
        "M7 Ridge + libur + cuaca": ("internal+libur+cuaca", C, Ridge(alpha=1.0)),
    }


def run_experiments(d: pd.DataFrame) -> dict:
    """Pembagian data berurutan waktu:
        latih    : awal data   - 30 Jun 2025  (memuat Idul Fitri 2025)
        validasi : 1 Jul 2025  - 31 Des 2025  (memilih model & hyperparameter)
        uji      : 1 Jan 2026  - akhir data   (memuat Idul Fitri 2026, hanya untuk laporan akhir)
    Setelah dipilih, model dilatih ulang pada latih+validasi lalu dinilai pada data uji.
    """
    hist = d[d[TARGET].notna()].dropna(subset=["level", "lag_14"]).copy()
    fit_set = hist[hist["tanggal"] < VAL_START]
    val = hist[(hist["tanggal"] >= VAL_START) & (hist["tanggal"] < TEST_START)]
    train = hist[hist["tanggal"] < TEST_START]
    test = hist[hist["tanggal"] >= TEST_START]
    win = pd.to_numeric(test["hari_ke_idul_fitri"], errors="coerce").notna().values
    results, preds, fitted = [], {}, {}

    def predict(model, feats, a, b):
        m = pickle.loads(pickle.dumps(model)).fit(a[feats], a["indeks"])
        return m, np.clip(m.predict(b[feats]), 0, None) * b["level"].values

    def record(name, fset, p_val, p_test, params="{}"):
        p_test = np.clip(np.asarray(p_test, float), 0, None)
        preds[name] = p_test
        m = _metrics(test[TARGET], p_test)
        m["val_mae"] = mean_absolute_error(val[TARGET], p_val)
        m["mae_lebaran"] = mean_absolute_error(test[TARGET].values[win], p_test[win]) if win.any() else np.nan
        results.append({"model_name": name, "feature_set": fset, **m, "n_train": len(train),
                        "n_test": len(test), "params": params})

    for name, (fset, feats, model) in _candidates().items():
        if name.startswith("B1"):
            record(name, fset, val["lag_7"], test["lag_7"])
        elif name.startswith("B2"):
            record(name, fset, val["level"], test["level"])
        else:
            _, p_val = predict(model, feats, fit_set, val)
            m, p_test = predict(model, feats, train, test)
            fitted[name] = (m, feats)
            record(name, fset, p_val, p_test)

    # hyperparameter tuning: alpha Ridge dipilih dari MAE validasi
    feats, rows = FEAT_INTERNAL + FEAT_LIBUR, []
    for alpha in [0.01, 0.1, 0.3, 1, 3, 10, 30, 100]:
        _, p_val = predict(Ridge(alpha=alpha), feats, fit_set, val)
        rows.append({"alpha": alpha, "val_mae": mean_absolute_error(val[TARGET], p_val)})
    grid = pd.DataFrame(rows).sort_values("val_mae").reset_index(drop=True)
    best = {"alpha": float(grid.iloc[0]["alpha"])}
    _, p_val = predict(Ridge(**best), feats, fit_set, val)
    m, p_test = predict(Ridge(**best), feats, train, test)
    name = "M8 Ridge + libur (tuned)"
    fitted[name] = (m, feats)
    record(name, "internal+libur", p_val, p_test, json.dumps(best))
    return {"train": train, "val": val, "test": test, "results": pd.DataFrame(results), "preds": preds,
            "fitted": fitted, "grid": grid}


def select_model(res: pd.DataFrame) -> str:
    """Model dipilih dari MAE periode validasi (BUKAN dari data uji, agar tidak bocor).
    Model bercuaca dikecualikan karena cuaca 7 hari ke depan belum diketahui saat meramal."""
    usable = res[~res["feature_set"].str.contains("cuaca") & ~res["feature_set"].eq("baseline")]
    return usable.sort_values("val_mae").iloc[0]["model_name"]


def train_and_forecast(batch_id: str) -> dict:
    db, run_id = get_db(), f"ml_{datetime.now():%Y%m%dT%H%M%S}"
    with task_log(batch_id, "ml_train_forecast") as stat:
        d = build_features(load_daily())
        exp = run_experiments(d)
        res, test = exp["results"], exp["test"]
        chosen = select_model(res)
        model, feats = exp["fitted"][chosen]
        res["is_selected"] = res["model_name"].eq(chosen)
        res["run_id"], res["split"] = run_id, "test"

        # latih ulang model terpilih dengan seluruh data historis untuk forecast 7 hari ke depan
        hist = d[d[TARGET].notna()].dropna(subset=["level", "lag_14"])
        final = pickle.loads(pickle.dumps(model)).fit(hist[feats], hist["indeks"])
        fut = d[d[TARGET].isna()].copy()
        resid = test[TARGET].values - exp["preds"][chosen]
        q_lo, q_hi = np.quantile(resid, [0.1, 0.9])
        fut_pred = np.clip(final.predict(fut[feats]) * fut["level"].values, 0, None)

        out_test = pd.DataFrame({"run_id": run_id, "tanggal": test["tanggal"].dt.date, "tipe": "test",
                                 "model_name": chosen, "aktual": test[TARGET].values,
                                 "prediksi": exp["preds"][chosen].round(2),
                                 "batas_bawah": np.clip(exp["preds"][chosen] + q_lo, 0, None).round(2),
                                 "batas_atas": (exp["preds"][chosen] + q_hi).round(2)})
        base = pd.DataFrame({"run_id": run_id, "tanggal": test["tanggal"].dt.date, "tipe": "test",
                             "model_name": "B1 Seasonal Naive (t-7)", "aktual": test[TARGET].values,
                             "prediksi": exp["preds"]["B1 Seasonal Naive (t-7)"], "batas_bawah": None, "batas_atas": None})
        out_fut = pd.DataFrame({"run_id": run_id, "tanggal": fut["tanggal"].dt.date, "tipe": "future",
                                "model_name": chosen, "aktual": None, "prediksi": fut_pred.round(2),
                                "batas_bawah": np.clip(fut_pred + q_lo, 0, None).round(2),
                                "batas_atas": (fut_pred + q_hi).round(2)})

        imp = permutation_importance(model, test[feats], test["indeks"], n_repeats=20, random_state=42,
                                     scoring="neg_mean_absolute_error")
        fi = pd.DataFrame({"run_id": run_id, "model_name": chosen, "feature": feats,
                           "importance": imp.importances_mean.round(6)}).sort_values("importance", ascending=False)

        db.copy_df("ml.model_run", res[["run_id", "model_name", "feature_set", "split", "mae", "rmse", "mape", "r2", "mae_lebaran", "val_mae",
                                        "n_train", "n_test", "params", "is_selected"]].round(4))
        db.copy_df("ml.forecast_harian", pd.concat([out_test, base, out_fut]))
        db.copy_df("ml.feature_importance", fi)

        lake = get_lake()
        lake.put(f"curated/models/{run_id}/model.pkl", pickle.dumps({"model": final, "features": feats}))
        lake.put(f"curated/models/{run_id}/metrics.json", res.to_json(orient="records", indent=2).encode())
        lake.put(f"curated/models/{run_id}/tuning_grid.csv", exp["grid"].to_csv(index=False).encode())
        stat["rows_in"], stat["rows_out"] = len(hist), len(out_fut)
        stat["message"] = f"model terpilih: {chosen}"
        log.info("\n%s", res[["model_name", "val_mae", "mae", "rmse", "mape", "r2", "mae_lebaran"]].round(3).to_string(index=False))
    return {"run_id": run_id, "selected": chosen}