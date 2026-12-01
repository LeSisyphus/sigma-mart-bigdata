"""Data lake dengan tiga zona di satu bucket:
    raw/      (bronze) file asli apa adanya, dipartisi per sumber dan tanggal ingest
    clean/    (silver) hasil cleaning dan validasi, format Parquet
    curated/  (gold)   dataset siap analitik dan artefak model
    quarantine/        baris yang ditolak quality gate
Backend: MinIO (S3-compatible) di Docker, atau folder lokal untuk uji.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pandas as pd

from . import config

try:
    import pyarrow  # noqa: F401
    HAS_PARQUET = True
except ImportError:  # lingkungan uji tanpa pyarrow memakai CSV
    HAS_PARQUET = False


class LocalLake:
    def __init__(self, root: Path = config.LOCAL_LAKE_DIR):
        self.root = Path(root)

    def put(self, key: str, data: bytes, metadata: dict | None = None) -> str:
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if metadata:
            path.with_name(path.name + ".meta.json").write_text(json.dumps(metadata, indent=2))
        return key

    def get(self, key: str) -> bytes:
        return (self.root / key).read_bytes()

    def list(self, prefix: str) -> list[str]:
        base = self.root / prefix
        if not base.exists():
            return []
        return sorted(str(p.relative_to(self.root)) for p in base.rglob("*")
                      if p.is_file() and not p.name.endswith(".meta.json"))

    def exists(self, key: str) -> bool:
        return (self.root / key).exists()


class MinioLake:
    def __init__(self):
        from minio import Minio
        self.client = Minio(config.MINIO_ENDPOINT, access_key=config.MINIO_ACCESS_KEY,
                            secret_key=config.MINIO_SECRET_KEY, secure=config.MINIO_SECURE)
        self.bucket = config.LAKE_BUCKET
        if not self.client.bucket_exists(self.bucket):
            self.client.make_bucket(self.bucket)

    def put(self, key: str, data: bytes, metadata: dict | None = None) -> str:
        meta = {k: str(v) for k, v in (metadata or {}).items()}
        self.client.put_object(self.bucket, key, io.BytesIO(data), len(data), metadata=meta)
        return key

    def get(self, key: str) -> bytes:
        resp = self.client.get_object(self.bucket, key)
        try:
            return resp.read()
        finally:
            resp.close()
            resp.release_conn()

    def list(self, prefix: str) -> list[str]:
        return sorted(o.object_name for o in self.client.list_objects(self.bucket, prefix=prefix, recursive=True))

    def exists(self, key: str) -> bool:
        try:
            self.client.stat_object(self.bucket, key)
            return True
        except Exception:
            return False


_lake = None


def get_lake():
    global _lake
    if _lake is None:
        _lake = MinioLake() if config.LAKE_BACKEND == "minio" else LocalLake()
    return _lake


def table_ext() -> str:
    return "parquet" if HAS_PARQUET else "csv"


def write_table(key_without_ext: str, df: pd.DataFrame) -> str:
    """Simpan DataFrame ke lake (Parquet bila tersedia)."""
    buf = io.BytesIO()
    if HAS_PARQUET:
        df.to_parquet(buf, index=False)
    else:
        df.to_csv(buf, index=False)
    return get_lake().put(f"{key_without_ext}.{table_ext()}", buf.getvalue())


def read_table(key: str) -> pd.DataFrame:
    data = io.BytesIO(get_lake().get(key))
    return pd.read_parquet(data) if key.endswith(".parquet") else pd.read_csv(data)