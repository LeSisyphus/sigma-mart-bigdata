"""DAG backup harian 02:00: dump database + salin raw zone ke folder backup (lokasi terpisah)."""
from datetime import datetime, timedelta

from airflow.decorators import dag, task

from sigmamart import audit, backup


@dag(dag_id="sigma_mart_backup_daily", schedule="0 2 * * *", start_date=datetime(2026, 11, 1), catchup=False,
     max_active_runs=1, tags=["sigma-mart", "disaster-recovery"],
     default_args={"retries": 2, "retry_delay": timedelta(minutes=5), "on_failure_callback": audit.notify_failure})
def sigma_mart_backup_daily():

    @task
    def backup_database(run_id=None) -> str:
        return backup.backup_database(run_id)

    @task
    def backup_raw_zone(run_id=None) -> int:
        return backup.backup_raw_zone(run_id)

    backup_database() >> backup_raw_zone()


sigma_mart_backup_daily()