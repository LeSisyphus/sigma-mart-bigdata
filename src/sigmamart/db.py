"""Akses database. Dua mode:
- sqlalchemy : dipakai di Docker/Airflow/Streamlit (psycopg2)
- psql       : memanggil klien psql lewat subprocess (untuk uji tanpa driver Python)
Keduanya punya API yang sama: execute, execute_script, query_df, copy_df.
"""
from __future__ import annotations

import io
import os
import subprocess

import pandas as pd

from . import config


def lit(value) -> str:
    """Ubah nilai Python menjadi literal SQL yang aman (untuk nilai internal pipeline)."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


class BaseDB:
    def execute(self, sql: str) -> None: ...
    def query_df(self, sql: str) -> pd.DataFrame: ...
    def copy_df(self, table: str, df: pd.DataFrame) -> None: ...

    def execute_script(self, path_or_sql, **params) -> None:
        sql = open(path_or_sql).read() if os.path.exists(str(path_or_sql)) else str(path_or_sql)
        for key, val in params.items():
            sql = sql.replace(f":{key}", str(val))
        self.execute(sql)

    def scalar(self, sql: str):
        df = self.query_df(sql)
        return None if df.empty else df.iloc[0, 0]


class SqlAlchemyDB(BaseDB):
    def __init__(self, url: str | None = None):
        from sqlalchemy import create_engine
        url = url or (f"postgresql+psycopg2://{config.DWH_USER}:{config.DWH_PASSWORD}"
                      f"@{config.DWH_HOST}:{config.DWH_PORT}/{config.DWH_DB}")
        self.engine = create_engine(url, pool_pre_ping=True)

    def execute(self, sql: str) -> None:
        raw = self.engine.raw_connection()
        try:
            with raw.cursor() as cur:
                cur.execute(sql)
            raw.commit()
        except Exception:
            raw.rollback()
            raise
        finally:
            raw.close()

    def query_df(self, sql: str) -> pd.DataFrame:
        with self.engine.connect() as con:
            return pd.read_sql_query(sql, con)

    def copy_df(self, table: str, df: pd.DataFrame) -> None:
        buf = io.StringIO()
        df.to_csv(buf, index=False, header=False, na_rep="\\N")
        buf.seek(0)
        cols = ",".join(df.columns)
        raw = self.engine.raw_connection()
        try:
            with raw.cursor() as cur:
                cur.copy_expert(f"COPY {table} ({cols}) FROM STDIN WITH (FORMAT csv, NULL '\\N')", buf)
            raw.commit()
        except Exception:
            raw.rollback()
            raise
        finally:
            raw.close()


class PsqlDB(BaseDB):
    def __init__(self):
        self.env = dict(os.environ, PGPASSWORD=config.DWH_PASSWORD)
        self.base = ["psql", "-h", config.DWH_HOST, "-p", str(config.DWH_PORT), "-U", config.DWH_USER,
                     "-d", config.DWH_DB, "-v", "ON_ERROR_STOP=1", "-q", "-X"]

    def _run(self, args, stdin=None) -> str:
        res = subprocess.run(self.base + args, input=stdin, capture_output=True, text=True, env=self.env)
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip())
        return res.stdout

    def execute(self, sql: str) -> None:
        self._run(["-1"], stdin=sql)   # -1: satu transaksi

    def query_df(self, sql: str) -> pd.DataFrame:
        out = self._run(["-c", f"COPY ({sql.rstrip().rstrip(';')}) TO STDOUT WITH (FORMAT csv, HEADER)"])
        return pd.read_csv(io.StringIO(out)) if out.strip() else pd.DataFrame()

    def copy_df(self, table: str, df: pd.DataFrame) -> None:
        buf = df.to_csv(index=False, header=False, na_rep="\\N")
        cols = ",".join(df.columns)
        self._run(["-c", f"\\copy {table} ({cols}) FROM STDIN WITH (FORMAT csv, NULL '\\N')"], stdin=buf)


_db = None


def get_db() -> BaseDB:
    global _db
    if _db is None:
        _db = PsqlDB() if config.DB_EXECUTOR == "psql" else SqlAlchemyDB()
    return _db