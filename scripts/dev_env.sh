# Pakai dari folder repo:  source scripts/dev_env.sh
# Memuat .env lalu mengarahkan koneksi ke layanan Docker lewat localhost.
set -a
source .env
set +a
export DWH_HOST=localhost
export DWH_PORT=5433
export LAKE_BACKEND=minio
export MINIO_ENDPOINT=localhost:9000
export PYTHONPATH="$PWD/src"
echo "Env lokal siap: PostgreSQL localhost:5433, MinIO localhost:9000"