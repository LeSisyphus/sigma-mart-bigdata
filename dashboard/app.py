"""Dashboard BI Sigma Mart (Streamlit).

Sumber data: HANYA data mart (schema mart), hasil ML (schema ml), dan ringkasan audit.
Akun database yang dipakai (dashboard) hanya punya hak SELECT pada schema tersebut.
Gaya visual mengikuti slide Kelompok 7 (navy, biru muda, lilac, lime, koral).
"""
import os
from datetime import timedelta

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import create_engine, text

st.set_page_config(page_title="Sigma Mart BI", layout="wide")

NAVY, SKY, LILAC, LIME, CORAL, PURPLE, GREY = "#16124F", "#BDE8F6", "#D0A2F7", "#E3F6A3", "#F26B5B", "#6B4BD8", "#9a9a9a"
URL = (f"postgresql+psycopg2://{os.getenv('DASHBOARD_DB_USER', 'dashboard')}:{os.getenv('DASHBOARD_DB_PASSWORD', '')}"
       f"@{os.getenv('DWH_HOST', 'localhost')}:{os.getenv('DWH_PORT', '5433')}/{os.getenv('DWH_DB', 'sigma_dwh')}")

st.markdown(f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@800&family=Inter:wght@400;600;700&display=swap');
html, body, [class*="css"] {{ font-family:'Inter',Arial,sans-serif; color:{NAVY}; }}
.stApp {{ background:#FFFFFF; }}
.block-container {{ padding-top:1.2rem; max-width:1300px; }}
header[data-testid="stHeader"] {{ background:transparent; }}
.topbar {{ display:flex; justify-content:space-between; font-weight:700; font-size:.8rem; letter-spacing:.02em; }}
.title {{ font-family:'Barlow Condensed',sans-serif; font-weight:800; font-size:3.4rem; line-height:1;
          text-transform:uppercase; margin:.4rem 0 .2rem 0; }}
.sub {{ font-size:1rem; margin-bottom:.8rem; }}
.sec {{ font-weight:700; font-size:.8rem; letter-spacing:.03em; text-transform:uppercase; margin:.6rem 0 .6rem 0; }}
.card {{ border-radius:24px; padding:16px 20px; color:{NAVY}; min-height:140px; }}
.card .lbl {{ font-weight:700; font-size:.74rem; text-transform:uppercase; letter-spacing:.03em; }}
.card .val {{ font-family:'Barlow Condensed',sans-serif; font-weight:800; font-size:1.9rem; line-height:1.1;
              margin-top:.25rem; white-space:nowrap; }}
.card .val.kecil {{ font-size:1.45rem; white-space:normal; }}
.card .note {{ font-size:.8rem; margin-top:.15rem; }}
.navy {{ background:{NAVY}; color:#fff; }} .navy .val {{ color:{LIME}; }}
.sky {{ background:{SKY}; }} .lilac {{ background:{LILAC}; }} .lime {{ background:{LIME}; }} .coral {{ background:{CORAL}; }}
.pill {{ background:{NAVY}; color:#fff; border-radius:18px; padding:12px 22px; font-size:.95rem; margin:.6rem 0; }}
.pill b {{ color:{LIME}; }}
section[data-testid="stSidebar"] {{ background:{NAVY}; }}
section[data-testid="stSidebar"] h1, section[data-testid="stSidebar"] label,
section[data-testid="stSidebar"] p, section[data-testid="stSidebar"] small,
section[data-testid="stSidebar"] [data-testid="stCaptionContainer"] {{ color:#fff !important; }}
section[data-testid="stSidebar"] input, section[data-testid="stSidebar"] [data-baseweb="select"] div {{ color:{NAVY} !important; }}
span[data-baseweb="tag"] {{ background:{LILAC} !important; color:{NAVY} !important; }}
div[data-baseweb="tab-list"] button[aria-selected="true"] {{ color:{NAVY}; border-bottom:3px solid {CORAL}; }}
div[data-baseweb="tab-list"] button {{ font-weight:700; }}
[data-testid="stToolbar"], .stAppDeployButton, #MainMenu {{ display:none !important; }}
</style>
""", unsafe_allow_html=True)


@st.cache_resource
def engine():
    return create_engine(URL, pool_pre_ping=True)


@st.cache_data(ttl=300)
def q(sql: str, **params) -> pd.DataFrame:
    with engine().connect() as con:
        return pd.read_sql_query(text(sql), con, params=params)


def rupiah(x: float) -> str:
    if abs(x) >= 1e9:
        return f"Rp{x / 1e9:,.2f} M".replace(",", "X").replace(".", ",").replace("X", ".")
    if abs(x) >= 1e6:
        return f"Rp{x / 1e6:,.1f} jt".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"Rp{x:,.0f}".replace(",", ".")


def angka(x: float, d: int = 0) -> str:
    return f"{x:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def kartu(col, warna, label, nilai, catatan="", kecil=False):
    kls = "val kecil" if kecil else "val"
    col.markdown(f'<div class="card {warna}"><div class="lbl">{label}</div>'
                 f'<div class="{kls}">{nilai}</div><div class="note">{catatan}</div></div>', unsafe_allow_html=True)


def pil(label, teks):
    st.markdown(f'<div class="pill"><b>{label}</b>&nbsp; {teks}</div>', unsafe_allow_html=True)


def sec(teks):
    st.markdown(f'<div class="sec">{teks}</div>', unsafe_allow_html=True)


def tata(fig, h=340):
    fig.update_layout(height=h, margin=dict(l=10, r=10, t=50, b=10), paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="rgba(0,0,0,0)", font=dict(color=NAVY, family="Inter"),
                      title_font=dict(size=14, color=NAVY))
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(gridcolor="#E6E3F5")
    return fig


def legenda_bawah(fig):
    """Legenda di bawah grafik supaya tidak menimpa judul."""
    return fig.update_layout(legend=dict(orientation="h", y=-0.12, x=0),
                             margin=dict(l=10, r=10, t=50, b=80))


def delta(now, before, pct=True):
    if not before:
        return "&nbsp;"
    return f"{(now / before - 1) * 100:+.1f}% vs periode lalu" if pct else f"{now - before:+.1f} vs periode lalu"


# ---------------------------------------------------------------------------
try:
    harian = q("SELECT * FROM mart.mv_penjualan_harian ORDER BY tanggal")
except Exception as exc:  # role dashboard/mart belum dibuat -> DAG belum pernah jalan
    st.error(f"Belum bisa membaca data mart: {exc}")
    st.info("Jalankan DAG sigma_mart_etl_daily di Airflow (http://localhost:8080) terlebih dahulu.")
    st.stop()
if harian.empty:
    st.warning("Data mart masih kosong. Jalankan DAG sigma_mart_etl_daily di Airflow terlebih dahulu.")
    st.stop()
harian["tanggal"] = pd.to_datetime(harian["tanggal"])
dmin, dmax = harian["tanggal"].min().date(), harian["tanggal"].max().date()

# ----------------------------- sidebar filter ------------------------------
st.sidebar.title("SIGMA MART.")
rentang = st.sidebar.date_input("Rentang tanggal", value=(max(dmin, dmax - timedelta(days=364)), dmax),
                                min_value=dmin, max_value=dmax)
if isinstance(rentang, tuple) and len(rentang) == 2:
    d1, d2 = pd.Timestamp(rentang[0]), pd.Timestamp(rentang[1])
else:
    d1, d2 = pd.Timestamp(dmin), pd.Timestamp(dmax)
# rentang yang diketik manual bisa melewati batas data: batasi ke data yang tersedia
if d1 > d2:
    d1, d2 = d2, d1
d1_asli, d2_asli = d1, d2
d1, d2 = max(d1, pd.Timestamp(dmin)), min(d2, pd.Timestamp(dmax))
if (d1, d2) != (d1_asli, d2_asli):
    st.sidebar.caption(f"Rentang dibatasi ke data yang tersedia: {d1:%d %b %Y} – {d2:%d %b %Y}.")
kategori_all = q("SELECT DISTINCT nama_kategori FROM mart.mv_kategori_bulanan ORDER BY 1")["nama_kategori"].tolist()
kategori = st.sidebar.multiselect("Kategori produk", kategori_all, default=kategori_all)
jenis = st.sidebar.multiselect("Jenis hari", ["Hari Biasa", "Libur Nasional", "Cuti Bersama"],
                               default=["Hari Biasa", "Libur Nasional", "Cuti Bersama"])
st.sidebar.divider()
etl = q("SELECT max(ended_at) AS t FROM audit.etl_log WHERE task_name='validate_dwh' AND status='SUCCESS'")
if not etl.empty and pd.notna(etl["t"].iloc[0]):
    st.sidebar.caption(f"Data terakhir dimuat: {pd.to_datetime(etl['t'].iloc[0]):%d %b %Y %H:%M}")

f = harian[(harian["tanggal"] >= d1) & (harian["tanggal"] <= d2) & harian["jenis_libur"].isin(jenis)]
prev = harian[(harian["tanggal"] >= d1 - (d2 - d1) - timedelta(days=1)) & (harian["tanggal"] < d1)
              & harian["jenis_libur"].isin(jenis)]   # pembanding memakai jenis hari yang sama

st.markdown('<div class="topbar"><span>UAS BIG DATA</span><span>KECERDASAN BISNIS</span>'
            '<span>SIGMA MART</span></div>', unsafe_allow_html=True)
st.markdown('<div class="title">Penjualan &amp; Forecast.</div>'
            '<div class="sub">Dashboard BI dari data mart, hasil model ML, dan audit pipeline</div>',
            unsafe_allow_html=True)
if not jenis or not kategori:
    st.warning("Pilih minimal satu " + ("jenis hari" if not jenis else "kategori produk")
               + " di sidebar agar dashboard dapat menghitung KPI dan grafik.")
    st.stop()
tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(["Ringkasan", "Kategori & Produk", "Pola Waktu & Libur",
                                              "Forecast (ML)", "Kualitas Data & Pipeline",
                                              "Estimasi Gender Pembeli"])

# =============================== TAB 1 =====================================
with tab1:
    sec("01 · Ringkasan")
    if set(kategori) != set(kategori_all):
        st.info("KPI Ringkasan dihitung per nota untuk seluruh kategori, karena satu nota bisa berisi "
                "beberapa kategori. Filter kategori berlaku di tab Kategori & Produk dan Estimasi Gender.")
    buka = f[f["jumlah_transaksi"] > 0]
    pbuka = prev[prev["jumlah_transaksi"] > 0]
    c = st.columns(5)
    omzet, trx, laba = f["omzet"].sum(), f["jumlah_transaksi"].sum(), f["laba"].sum()
    kartu(c[0], "navy", "Omzet", rupiah(omzet), delta(omzet, prev["omzet"].sum()))
    kartu(c[1], "sky", "Transaksi", angka(trx), delta(trx, prev["jumlah_transaksi"].sum()))
    kartu(c[2], "lilac", "Transaksi / hari buka", angka(buka["jumlah_transaksi"].mean(), 1),
          delta(buka["jumlah_transaksi"].mean(), pbuka["jumlah_transaksi"].mean(), pct=False) if len(pbuka) else "&nbsp;")
    kartu(c[3], "lime", "Rata-rata nilai nota", rupiah(omzet / max(trx, 1)))
    kartu(c[4], "coral", "Margin laba kotor", f"{laba / max(omzet, 1) * 100:.1f}%")
    st.caption("Perubahan dibanding periode sebelumnya dengan panjang yang sama.")

    g = harian[(harian["tanggal"] >= d1) & (harian["tanggal"] <= d2)].copy()
    g["rata2_28"] = g["jumlah_transaksi"].rolling(28, min_periods=7).mean()
    fig = go.Figure()
    fig.add_bar(x=g["tanggal"], y=g["jumlah_transaksi"], name="Transaksi harian", marker_color=LILAC)
    fig.add_scatter(x=g["tanggal"], y=g["rata2_28"], name="Rata-rata 28 hari", line=dict(color=NAVY, width=3))
    lib = g[g["is_libur"].astype(str).str.lower().isin(["true", "t"])]
    fig.add_scatter(x=lib["tanggal"], y=lib["jumlah_transaksi"], mode="markers", name="Hari libur",
                    marker=dict(color=CORAL, size=7), text=lib["nama_libur"])
    fig.update_layout(yaxis_title="Jumlah transaksi", title="Transaksi harian")
    st.plotly_chart(legenda_bawah(tata(fig, 420)), use_container_width=True)

    bln = f.assign(bulan=f["tanggal"].dt.to_period("M").dt.to_timestamp()).groupby("bulan").agg(
        omzet=("omzet", "sum"), laba=("laba", "sum"), trx=("jumlah_transaksi", "sum")).reset_index()
    bln["margin"] = bln["laba"] / bln["omzet"] * 100
    col1, col2 = st.columns(2)
    col1.plotly_chart(tata(px.bar(bln, x="bulan", y="omzet", title="Omzet per bulan", color_discrete_sequence=[PURPLE])
                           .update_layout(yaxis_title="Rupiah", xaxis_title=None), 300), use_container_width=True)
    col2.plotly_chart(tata(px.line(bln, x="bulan", y="margin", markers=True, title="Margin laba kotor per bulan (%)",
                                   color_discrete_sequence=[CORAL]).update_layout(xaxis_title=None), 300),
                      use_container_width=True)

# =============================== TAB 2 =====================================
with tab2:
    sec("02 · Kategori & produk")
    kb = q("SELECT * FROM mart.mv_kategori_bulanan WHERE bulan_awal BETWEEN :a AND :b",
           a=d1.replace(day=1).date(), b=d2.date())
    kb = kb[kb["nama_kategori"].isin(kategori)]
    k = kb.groupby("nama_kategori").agg(omzet=("omzet", "sum"), laba=("laba", "sum")).reset_index()
    k["porsi"] = k["omzet"] / k["omzet"].sum() * 100
    k["margin"] = k["laba"] / k["omzet"] * 100
    k = k.sort_values("porsi")

    if len(k):
        tiga = k.sort_values("porsi", ascending=False).head(3)
        c = st.columns(3)
        for i, (w, r) in enumerate(zip(["coral", "lilac", "sky"], tiga.itertuples())):
            kartu(c[i], w, f"#{i + 1} · {r.nama_kategori}", f"{r.porsi:.1f}%",
                  f"{rupiah(r.omzet)} · margin {r.margin:.1f}%")
        st.write("")

    col1, col2 = st.columns(2)
    col1.plotly_chart(tata(px.bar(k, x="porsi", y="nama_kategori", orientation="h", text=k["porsi"].round(1),
                                  title="Porsi omzet per kategori (%)", color_discrete_sequence=[PURPLE])
                           .update_layout(yaxis_title=None, xaxis_title=None), 420), use_container_width=True)
    col2.plotly_chart(tata(px.bar(k, x="margin", y="nama_kategori", orientation="h", text=k["margin"].round(1),
                                  title="Margin laba per kategori (%)", color_discrete_sequence=[CORAL])
                           .update_layout(yaxis_title=None, xaxis_title=None), 420), use_container_width=True)
    if len(k):
        top2 = k.sort_values("porsi", ascending=False).head(2)
        pil("INSIGHT", f"{top2['nama_kategori'].iloc[0]} dan {top2['nama_kategori'].iloc[-1]} menyumbang "
            f"{top2['porsi'].sum():.1f}% omzet dengan margin {top2['margin'].iloc[0]:.1f}% dan "
            f"{top2['margin'].iloc[-1]:.1f}%. Kategori bermargin tinggi layak ditonjolkan di rak depan kasir.")

    pb = q("SELECT nama_produk, nama_kategori, sum(kuantitas) AS kuantitas, sum(omzet) AS omzet, sum(laba) AS laba "
           "FROM mart.mv_produk_bulanan WHERE bulan_awal BETWEEN :a AND :b GROUP BY 1,2 ORDER BY omzet DESC LIMIT 200",
           a=d1.replace(day=1).date(), b=d2.date())
    pb = pb[pb["nama_kategori"].isin(kategori)].head(15)
    pb["margin %"] = (pb["laba"] / pb["omzet"] * 100).round(1)
    sec("15 produk dengan omzet terbesar")
    st.dataframe(pb.rename(columns={"nama_produk": "Produk", "nama_kategori": "Kategori", "kuantitas": "Terjual",
                                    "omzet": "Omzet (Rp)", "laba": "Laba (Rp)"}),
                 hide_index=True, use_container_width=True)

# =============================== TAB 3 =====================================
with tab3:
    sec("03 · Pola waktu & libur")
    jh = q("SELECT * FROM mart.mv_jam_hari")
    hm = jh.pivot_table(index="hari", columns="jam_key", values="jumlah_transaksi", fill_value=0)
    hm = hm.reindex(["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"])
    st.plotly_chart(tata(px.imshow(hm, aspect="auto", color_continuous_scale=[[0, "#FFFFFF"], [0.5, LILAC], [1, NAVY]],
                                   labels=dict(x="Jam", y="Hari", color="Transaksi"),
                                   title="Kepadatan transaksi per jam dan hari (seluruh periode)"), 360),
                    use_container_width=True)
    jam = jh.groupby("jam_key")["jumlah_transaksi"].sum()
    puncak = jam.sort_values(ascending=False).head(2)
    pil("INSIGHT", f"jam {puncak.index[0]:02d}.00 dan {puncak.index[1]:02d}.00 menyumbang "
        f"{puncak.sum() / jam.sum() * 100:.1f}% transaksi. Jadwalkan penjaga tambahan pada jam tersebut.")

    h = harian.copy()
    h["level"] = h["jumlah_transaksi"].where(h["jenis_libur"] == "Hari Biasa").rolling(29, center=True,
                                                                                      min_periods=10).median()
    h["indeks"] = h["jumlah_transaksi"] / h["level"]
    off = pd.to_numeric(h["hari_ke_idul_fitri"], errors="coerce")
    prof = h[off.notna()].assign(off=off[off.notna()].astype(int)).groupby("off")["indeks"].mean().reset_index()
    prof["label"] = prof["off"].map(lambda o: "H" if o == 0 else f"H{o:+d}")
    col1, col2 = st.columns(2)
    col1.plotly_chart(tata(px.bar(prof, x="label", y="indeks", title="Indeks transaksi sekitar Idul Fitri (1,0 = hari biasa)",
                                  color_discrete_sequence=[CORAL]).add_hline(y=1, line_dash="dash", line_color=GREY)
                           .update_layout(xaxis_title=None), 340), use_container_width=True)
    jl = h.groupby("jenis_libur")["indeks"].mean().reset_index()
    col2.plotly_chart(tata(px.bar(jl, x="jenis_libur", y="indeks", title="Rata-rata indeks per jenis hari",
                                  color_discrete_sequence=[PURPLE]).add_hline(y=1, line_dash="dash", line_color=GREY)
                           .update_layout(xaxis_title=None), 340), use_container_width=True)
    w = f[(f["jumlah_transaksi"] > 0) & f["jam_hujan"].notna()]
    if len(w) > 10:
        r = w["jam_hujan"].corr(w["jumlah_transaksi"])
        st.plotly_chart(tata(px.scatter(w, x="jam_hujan", y="jumlah_transaksi", opacity=0.55,
                                        title=f"Jam hujan vs transaksi harian (korelasi r = {r:.3f})",
                                        color_discrete_sequence=[NAVY]), 320), use_container_width=True)

# =============================== TAB 4 =====================================
with tab4:
    sec("04 · Forecast (ML)")
    run = q("SELECT run_id FROM ml.model_run ORDER BY trained_at DESC LIMIT 1")
    if run.empty:
        st.warning("Belum ada hasil model. Jalankan DAG sigma_mart_ml_forecast.")
    else:
        rid = run["run_id"].iloc[0]
        mr = q("SELECT * FROM ml.model_run WHERE run_id=:r ORDER BY model_name", r=rid)
        sel = mr[mr["is_selected"]].iloc[0]
        base = mr[mr["model_name"].str.startswith("B2")].iloc[0]
        fc = q("SELECT * FROM ml.forecast_harian WHERE run_id=:r ORDER BY tanggal", r=rid)
        fut = fc[fc["tipe"] == "future"]
        c = st.columns(4)
        kartu(c[0], "navy", "Model terpilih", sel["model_name"].split(" ", 1)[1], kecil=True)
        kartu(c[1], "sky", "MAE uji (transaksi/hari)", f"{sel['mae']:.2f}",
              f"{(sel['mae'] / base['mae'] - 1) * 100:+.1f}% vs baseline")
        kartu(c[2], "lilac", "MAE periode Lebaran", f"{sel['mae_lebaran']:.2f}",
              f"{(sel['mae_lebaran'] / base['mae_lebaran'] - 1) * 100:+.1f}% vs baseline")
        kartu(c[3], "lime", "Prediksi 7 hari ke depan", f"{fut['prediksi'].sum():.0f}", "transaksi")
        st.write("")

        t = fc[(fc["tipe"] == "test")]
        fig = go.Figure()
        a = t[t["model_name"] == sel["model_name"]]
        fig.add_scatter(x=a["tanggal"], y=a["aktual"], name="Aktual", line=dict(color=GREY, width=1.5))
        fig.add_scatter(x=a["tanggal"], y=a["prediksi"], name=f"Prediksi {sel['model_name'].split(' ', 1)[0]}",
                        line=dict(color=PURPLE, width=2.5))
        b = t[t["model_name"].str.startswith("B1")]
        fig.add_scatter(x=b["tanggal"], y=b["prediksi"], name="Baseline t-7", line=dict(color=CORAL, width=1, dash="dot"),
                        visible="legendonly")
        fig.add_scatter(x=fut["tanggal"], y=fut["batas_atas"], mode="lines", line=dict(width=0),
                        showlegend=False, hoverinfo="skip")
        fig.add_scatter(x=fut["tanggal"], y=fut["batas_bawah"], mode="lines", fill="tonexty", line=dict(width=0),
                        fillcolor="rgba(208,162,247,0.45)", name="Rentang 80%")
        fig.add_scatter(x=fut["tanggal"], y=fut["prediksi"], name="Forecast 7 hari", line=dict(color=NAVY, width=3),
                        mode="lines+markers")
        fig.update_layout(title="Aktual vs prediksi (60 hari terakhir) dan forecast 7 hari",
                          yaxis_title="Transaksi per hari")
        fig.update_xaxes(range=[pd.to_datetime(fut["tanggal"]).min() - pd.Timedelta(days=60),
                                pd.to_datetime(fut["tanggal"]).max() + pd.Timedelta(days=1)])
        st.plotly_chart(legenda_bawah(tata(fig, 460)), use_container_width=True)

        col1, col2 = st.columns([3, 2])
        show = mr[["model_name", "feature_set", "val_mae", "mae", "rmse", "mape", "r2", "mae_lebaran", "is_selected"]]
        col1.markdown('<div class="sec">Perbandingan model</div>', unsafe_allow_html=True)
        col1.dataframe(show.rename(columns={"model_name": "Model", "feature_set": "Fitur", "val_mae": "MAE validasi",
                                            "mae": "MAE uji", "rmse": "RMSE", "mape": "MAPE %", "r2": "R²",
                                            "mae_lebaran": "MAE Lebaran", "is_selected": "Terpilih"}),
                       hide_index=True, use_container_width=True)
        fi = q("SELECT feature, importance FROM ml.feature_importance WHERE run_id=:r ORDER BY importance DESC LIMIT 10", r=rid)
        col2.plotly_chart(tata(px.bar(fi.sort_values("importance"), x="importance", y="feature", orientation="h",
                                      title="Pengaruh fitur (permutation importance)", color_discrete_sequence=[NAVY])
                               .update_layout(yaxis_title=None), 380), use_container_width=True)
        st.dataframe(fut[["tanggal", "prediksi", "batas_bawah", "batas_atas"]].rename(columns={
            "tanggal": "Tanggal", "prediksi": "Prediksi", "batas_bawah": "Batas bawah", "batas_atas": "Batas atas"}).round(0),
            hide_index=True)

# =============================== TAB 5 =====================================
with tab5:
    sec("05 · Kualitas data & pipeline")
    log = q("SELECT batch_id, task_name, status, started_at, duration_sec, rows_in, rows_out, rows_rejected, message "
            "FROM audit.etl_log ORDER BY started_at DESC LIMIT 200")
    c = st.columns(4)
    last = log[log["task_name"] == "validate_dwh"].head(1)
    bid = str(last["batch_id"].iloc[0]) if len(last) else "-"
    kartu(c[0], "navy", "Batch terakhir", bid.replace("manual__", "")[:16].replace("T", " "),
          "dijalankan manual" if bid.startswith("manual__") else "terjadwal")
    kartu(c[1], "lime", "Task sukses", f"{(log['status'] == 'SUCCESS').mean() * 100:.0f}%", "200 log terakhir")
    kartu(c[2], "coral", "Task gagal", int((log["status"] == "FAILED").sum()))
    kartu(c[3], "lilac", "Peringatan", int((log["status"] == "WARNING").sum()))
    st.write("")
    dq = q("SELECT * FROM audit.dq_summary WHERE batch_id = (SELECT batch_id FROM audit.etl_log "
           "WHERE task_name='transform_stage' AND status='SUCCESS' ORDER BY started_at DESC LIMIT 1) ORDER BY check_name")
    if len(dq):
        dq["pass %"] = dq["pass_rate"] * 100
        tinggi = max(520, 26 * len(dq) + 180)
        fig = px.bar(dq.sort_values("pass %"), x="pass %", y="check_name", orientation="h",
                     color="dimension", title="Pass rate pemeriksaan kualitas data (batch terakhir)",
                     range_x=[95, 100.2],
                     color_discrete_sequence=[NAVY, PURPLE, LILAC, CORAL, SKY, LIME])
        fig.update_layout(yaxis_title=None, xaxis_title="Pass rate (%)", bargap=0.25)
        fig.update_yaxes(dtick=1)
        st.plotly_chart(tata(fig, tinggi).update_layout(
            legend=dict(orientation="h", y=1.0, yanchor="bottom", x=0, title_text=""),
            margin=dict(l=10, r=10, t=110, b=40)), use_container_width=True)
    sec("Log task ETL")
    st.dataframe(log, hide_index=True, use_container_width=True)

# =============================== TAB 6 =====================================
with tab6:
    sec("06 · Estimasi gender pembeli")
    st.markdown('<div class="sub">CrediBook tidak mencatat gender pembeli. Porsi gender di sini adalah ESTIMASI '
                'dari dataset acuan luar yang dikalikan ke omzet kategori sepadan. Skenario Istanbul memakai '
                'Customer Shopping Dataset (mal di Istanbul), skenario Myanmar memakai Supermarket Sales '
                '(supermarket di Myanmar). Rokok di kedua skenario memakai GATS Indonesia 2021. Bukan catatan kasir.</div>',
                unsafe_allow_html=True)
    try:
        eg = q("SELECT * FROM mart.mv_estimasi_gender_bulanan WHERE bulan_awal BETWEEN :a AND :b",
               a=d1.replace(day=1).date(), b=d2.date())
    except Exception as exc:
        eg = pd.DataFrame()
        pil("PERINGATAN", f"Mart estimasi gender belum tersedia: {exc}")
    if len(eg):
        eg = eg[eg["nama_kategori"].isin(kategori) & (eg["skenario"] != "tanpa peta")].copy()
        for col in ["omzet", "est_omzet_perempuan", "est_omzet_laki", "porsi_perempuan"]:
            eg[col] = pd.to_numeric(eg[col])
    if eg.empty or eg["porsi_perempuan"].isna().all():
        pil("INFO", "Belum ada estimasi. Pastikan file customer_shopping, supermarket_sales, dan gats ada di "
            "data/source/external, lalu jalankan pipeline (task estimasi_gender).")
    else:
        # ringkasan tiap skenario -> rentang estimasi
        est_all = eg[eg["sumber_acuan"] != "tidak_ada"]
        ring = est_all.groupby("skenario")[["est_omzet_perempuan", "est_omzet_laki", "omzet"]].sum()
        ring["pct_perempuan"] = ring["est_omzet_perempuan"] / (ring["est_omzet_perempuan"] + ring["est_omzet_laki"]) * 100
        total_per_skenario = eg.groupby("skenario")["omzet"].sum()
        ring["cakupan"] = ring["omzet"] / total_per_skenario * 100
        lo, hi = ring["pct_perempuan"].min(), ring["pct_perempuan"].max()
        c = st.columns(3)
        kartu(c[0], "navy", "Est. omzet dari pembeli perempuan", f"{lo:.1f}% – {hi:.1f}%",
              "Rentang antar skenario acuan (Istanbul vs Myanmar).")
        kartu(c[1], "sky", "Est. omzet dari pembeli laki-laki", f"{100 - hi:.1f}% – {100 - lo:.1f}%")
        kartu(c[2], "lilac", "Omzet yang bisa diestimasi", f"{ring['cakupan'].mean():.1f}%",
              "Obat, Perlengkapan Bayi, dan Lainnya tidak punya padanan di dataset acuan.")
        st.write("")

        sk = st.radio("Skenario acuan untuk grafik", sorted(ring.index), horizontal=True)
        est = est_all[est_all["skenario"] == sk]
        k = (est.groupby("nama_kategori")[["est_omzet_perempuan", "est_omzet_laki"]].sum()
                .reset_index().melt(id_vars="nama_kategori", var_name="gender", value_name="omzet"))
        k["gender"] = k["gender"].map({"est_omzet_perempuan": "Perempuan", "est_omzet_laki": "Laki-laki"})
        urut = est.groupby("nama_kategori")["omzet"].sum().sort_values().index.tolist()
        warna_gender = {"Perempuan": CORAL, "Laki-laki": NAVY}

        col1, col2 = st.columns(2)
        fig1 = px.bar(k, x="omzet", y="nama_kategori", color="gender", orientation="h",
                      category_orders={"nama_kategori": urut[::-1]},
                      color_discrete_map=warna_gender,
                      title=f"Estimasi omzet per gender per kategori (skenario {sk})")
        fig1.update_layout(yaxis_title=None, xaxis_title="Rupiah")
        col1.plotly_chart(legenda_bawah(tata(fig1, 420)), use_container_width=True)

        b = (est.groupby("bulan_awal")[["est_omzet_perempuan", "est_omzet_laki"]].sum().reset_index()
                .melt(id_vars="bulan_awal", var_name="gender", value_name="omzet"))
        b["gender"] = b["gender"].map({"est_omzet_perempuan": "Perempuan", "est_omzet_laki": "Laki-laki"})
        fig2 = px.line(b, x="bulan_awal", y="omzet", color="gender", markers=True,
                       color_discrete_map=warna_gender,
                       title=f"Estimasi omzet per gender per bulan (skenario {sk})")
        fig2.update_layout(xaxis_title=None, yaxis_title="Rupiah")
        col2.plotly_chart(legenda_bawah(tata(fig2, 420)), use_container_width=True)

        acuan = (est_all.drop_duplicates(["nama_kategori", "skenario"])
                        .pivot(index="nama_kategori", columns="skenario", values="porsi_perempuan") * 100).round(1)
        acuan.columns = [f"Porsi perempuan, {c} (%)" for c in acuan.columns]
        sec("Porsi perempuan per kategori menurut tiap acuan")
        st.dataframe(acuan.reset_index().rename(columns={"nama_kategori": "Kategori Sigma Mart"}),
                     hide_index=True, use_container_width=True)

        top = est.groupby("nama_kategori")["est_omzet_laki"].sum().idxmax()
        pil("INSIGHT", f"di kedua skenario, sekitar {100 - hi:.0f}–{100 - lo:.0f}% omzet yang bisa diestimasi "
            f"diperkirakan berasal dari pembeli laki-laki, terutama dari kategori {top}. Hasilnya hampir sama "
            "walau acuan diganti, karena porsi omzet terbesar ditentukan oleh rokok (acuan GATS). "
            "Promo bundling rokok + minuman di dekat kasir menyasar segmen terbesar ini, sementara "
            "kategori sembako dan perawatan cocok untuk promo belanja rumah tangga.")