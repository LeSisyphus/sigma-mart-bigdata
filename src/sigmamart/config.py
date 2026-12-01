"""Konfigurasi terpusat. Semua nilai diambil dari environment variable (.env)."""
import os
from pathlib import Path

ROOT = Path(os.getenv("SIGMA_HOME", Path(__file__).resolve().parents[2]))
DATA_DIR = ROOT / "data"
SOURCE_CREDIBOOK = Path(os.getenv("SOURCE_CREDIBOOK", DATA_DIR / "source" / "credibook"))
SOURCE_EXTERNAL = Path(os.getenv("SOURCE_EXTERNAL", DATA_DIR / "source" / "external"))
REFERENCE_DIR = DATA_DIR / "reference"
SQL_DIR = ROOT / "sql"
BACKUP_DIR = Path(os.getenv("BACKUP_DIR", ROOT / "backups"))

# Data lake: "minio" (Docker) atau "local" (folder biasa, untuk uji tanpa Docker)
LAKE_BACKEND = os.getenv("LAKE_BACKEND", "local")
LOCAL_LAKE_DIR = Path(os.getenv("LOCAL_LAKE_DIR", DATA_DIR / "lake"))
LAKE_BUCKET = os.getenv("LAKE_BUCKET", "sigma-datalake")
MINIO_ENDPOINT = os.getenv("MINIO_ENDPOINT", "minio:9000")
MINIO_ACCESS_KEY = os.getenv("MINIO_ROOT_USER", "minioadmin")
MINIO_SECRET_KEY = os.getenv("MINIO_ROOT_PASSWORD", "minioadmin")
MINIO_SECURE = os.getenv("MINIO_SECURE", "false").lower() == "true"

# Data warehouse
DB_EXECUTOR = os.getenv("DB_EXECUTOR", "sqlalchemy")   # sqlalchemy | psql
DWH_HOST = os.getenv("DWH_HOST", "postgres")
DWH_PORT = int(os.getenv("DWH_PORT", "5432"))
DWH_DB = os.getenv("DWH_DB", "sigma_dwh")
DWH_USER = os.getenv("DWH_USER", "sigma")
DWH_PASSWORD = os.getenv("DWH_PASSWORD", "sigma")

# Data quality
QUALITY_REJECT_THRESHOLD = float(os.getenv("QUALITY_REJECT_THRESHOLD", "0.02"))  # 2%

# Lokasi toko untuk API cuaca (Banjarmasin)
LATITUDE = float(os.getenv("STORE_LATITUDE", "-3.3194"))
LONGITUDE = float(os.getenv("STORE_LONGITUDE", "114.5908"))
TIMEZONE = os.getenv("STORE_TIMEZONE", "Asia/Makassar")
OPEN_METEO_URL = os.getenv("OPEN_METEO_URL", "https://archive-api.open-meteo.com/v1/archive")

# Notifikasi kegagalan (opsional, kosongkan bila tidak dipakai)
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")