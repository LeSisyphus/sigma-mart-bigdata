"""DAG ML: latih ulang model forecast dari data mart dan simpan prediksi 7 hari ke depan.

Data-aware scheduling: DAG ini otomatis berjalan setiap kali DAG ETL selesai memperbarui
data mart (Dataset MART_PENJUALAN), sehingga model selalu memakai data terbaru dan
tidak pernah berjalan sebelum ETL selesai.
"""
from datetime import datetime, timedelta

from airflow.datasets import Dataset
from airflow.decorators import dag, task

from sigmamart import audit, ml

MART_PENJUALAN = Dataset("postgres://sigma_dwh/mart/mv_penjualan_harian")


@dag(dag_id="sigma_mart_ml_forecast", schedule=[MART_PENJUALAN], start_date=datetime(2026, 11, 1),
     catchup=False, max_active_runs=1, tags=["sigma-mart", "ml"],
     default_args={"retries": 1, "retry_delay": timedelta(minutes=5), "on_failure_callback": audit.notify_failure})
def sigma_mart_ml_forecast():

    @task
    def train_and_forecast(run_id=None) -> dict:
        return ml.train_and_forecast(run_id)

    train_and_forecast()


sigma_mart_ml_forecast()