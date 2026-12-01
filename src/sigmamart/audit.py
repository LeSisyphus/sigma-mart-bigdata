"""Pencatatan operasional: etl_log, dq_issue_log, dq_summary, notifikasi kegagalan."""
from __future__ import annotations

import logging
import time
from contextlib import contextmanager

import pandas as pd

from . import config
from .db import get_db, lit

log = logging.getLogger("sigmamart")
if not log.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@contextmanager
def task_log(batch_id: str, task_name: str):
    """Catat status task ke audit.etl_log. Pemakaian:
        with task_log(batch, "transform") as stat:
            stat["rows_in"] = ...
    """
    db = get_db()
    stat = {"rows_in": None, "rows_out": None, "rows_rejected": None, "message": None, "status": "SUCCESS"}
    t0 = time.time()
    db.execute(f"INSERT INTO audit.etl_log (batch_id, task_name, status) VALUES ({lit(batch_id)}, {lit(task_name)}, 'RUNNING')")
    try:
        yield stat
    except Exception as exc:
        stat["status"], stat["message"] = "FAILED", f"{type(exc).__name__}: {exc}"[:2000]
        raise
    finally:
        dur = round(time.time() - t0, 2)
        db.execute(
            "UPDATE audit.etl_log SET "
            f"status={lit(stat['status'])}, ended_at=now(), duration_sec={dur}, "
            f"rows_in={lit(stat['rows_in'])}, rows_out={lit(stat['rows_out'])}, "
            f"rows_rejected={lit(stat['rows_rejected'])}, message={lit(stat['message'])} "
            f"WHERE log_id = (SELECT max(log_id) FROM audit.etl_log WHERE batch_id={lit(batch_id)} "
            f"AND task_name={lit(task_name)} AND status='RUNNING')")
        log.info("[%s] %s %s dalam %.2f dtk (in=%s out=%s reject=%s)", batch_id, task_name, stat["status"], dur,
                 stat["rows_in"], stat["rows_out"], stat["rows_rejected"])


def write_issues(batch_id: str, issues: pd.DataFrame) -> None:
    if issues is None or issues.empty:
        return
    df = issues.copy()
    df.insert(0, "batch_id", batch_id)
    cols = ["batch_id", "rule_id", "rule_name", "severity", "entity", "record_ref", "source_file", "detail"]
    get_db().copy_df("audit.dq_issue_log", df[cols])


def write_summary(batch_id: str, summary: pd.DataFrame) -> None:
    db = get_db()
    db.execute(f"DELETE FROM audit.dq_summary WHERE batch_id={lit(batch_id)}")
    df = summary.copy()
    df.insert(0, "batch_id", batch_id)
    db.copy_df("audit.dq_summary", df[["batch_id", "check_name", "dimension", "checked_rows", "failed_rows", "pass_rate"]])


def notify_failure(context: dict | None = None, message: str | None = None) -> None:
    """Callback kegagalan Airflow: tulis log dan kirim Telegram bila token diisi."""
    if context:
        ti = context.get("task_instance")
        message = (f"Sigma Mart pipeline GAGAL\nDAG: {ti.dag_id}\nTask: {ti.task_id}\n"
                   f"Run: {context.get('run_id')}\nPercobaan: {ti.try_number}\nError: {context.get('exception')}")
    log.error(message)
    if config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID:
        try:
            import requests
            requests.post(f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                          data={"chat_id": config.TELEGRAM_CHAT_ID, "text": message[:4000]}, timeout=10)
        except Exception as exc:  # notifikasi tidak boleh menggagalkan callback
            log.warning("Gagal mengirim Telegram: %s", exc)