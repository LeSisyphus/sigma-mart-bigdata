"""DAG harian: ingestion -> data lake -> transform/staging -> quality gate -> DWH -> data mart.

Jadwal 00:30 WITA, setelah admin toko menaruh ekspor CrediBook ke folder inbox (00:15-00:30).
"""
from datetime import date, datetime, timedelta

from airflow.datasets import Dataset
from airflow.decorators import dag, task
from airflow.exceptions import AirflowFailException
from airflow.models.param import Param

from sigmamart import audit, gender, ingest, pipeline

MART_PENJUALAN = Dataset("postgres://sigma_dwh/mart/mv_penjualan_harian")

DEFAULT_ARGS = {
    "owner": "pengelola-data",
    "retries": 2,                              # retry otomatis untuk gangguan sementara
    "retry_delay": timedelta(minutes=2),
    "retry_exponential_backoff": True,
    "execution_timeout": timedelta(minutes=30),
    "on_failure_callback": audit.notify_failure,   # callback: log + Telegram (opsional)
}


@dag(dag_id="sigma_mart_etl_daily", schedule="30 0 * * *", start_date=datetime(2026, 11, 1),
     catchup=False, max_active_runs=1, default_args=DEFAULT_ARGS, tags=["sigma-mart", "etl"],
     params={"full_reprocess": Param(False, type="boolean",
                                     description="True = proses ulang seluruh raw zone (reprocessing)")},
     doc_md=__doc__)
def sigma_mart_etl_daily():

    @task
    def init_schema():
        pipeline.init_db()           # idempoten: CREATE ... IF NOT EXISTS

    @task
    def ingest_credibook(run_id=None) -> list:
        return ingest.ingest_credibook(run_id)

    @task
    def ingest_external_files(run_id=None) -> list:
        return ingest.ingest_static_external(run_id)

    @task
    def ingest_weather_api(run_id=None) -> list:
        return ingest.ingest_weather_api(run_id, date(2024, 8, 30), date.today())

    @task
    def transform_stage(new_files: list, params=None, run_id=None) -> dict:
        full = bool(params.get("full_reprocess"))
        return pipeline.transform_and_stage(run_id, None if full else new_files, full=full)

    @task
    def quality_gate(stats: dict, run_id=None) -> dict:
        try:
            return pipeline.quality_gate(run_id, stats)
        except pipeline.QualityGateError as exc:
            raise AirflowFailException(f"Quality gate gagal, data tidak dimuat ke DWH: {exc}")  # tanpa retry

    @task
    def load_dwh(gate: dict, stats: dict, run_id=None) -> dict:
        if stats.get("skipped"):
            return {"loaded": 0}
        return pipeline.load_dwh(run_id)

    @task
    def refresh_marts(load: dict, run_id=None) -> dict:
        return pipeline.refresh_marts(run_id)

    @task(outlets=[MART_PENJUALAN])   # memicu DAG sigma_mart_ml_forecast
    def validate_dwh(marts: dict, run_id=None) -> None:
        try:
            pipeline.validate_dwh(run_id)
        except pipeline.QualityGateError as exc:
            raise AirflowFailException(str(exc))
    @task
    def estimasi_gender(run_id=None) -> dict:
        # analisis tambahan; berjalan setelah validasi, tidak menghambat DAG ML
        return gender.run(run_id)
    
    init = init_schema()
    files = ingest_credibook()
    ext = ingest_external_files()
    wx = ingest_weather_api()
    init >> [files, ext]
    ext >> wx
    stats = transform_stage(files)
    wx >> stats
    gate = quality_gate(stats)
    validate_dwh(refresh_marts(load_dwh(gate, stats))) >> estimasi_gender()


sigma_mart_etl_daily()