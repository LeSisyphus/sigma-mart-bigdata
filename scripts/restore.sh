#!/usr/bin/env bash
# Restore database dari file backup (disaster recovery).
# Pemakaian: ./scripts/restore.sh                   -> pakai dump terbaru di backups/db/
#            ./scripts/restore.sh backups/db/x.dump -> pakai file tertentu
# Setelah restore, jalankan ulang DAG ETL: pipeline idempoten (UPSERT), data hari yang
# belum ada di backup akan dimuat ulang dari raw zone data lake.
set -euo pipefail
cd "$(dirname "$0")/.."
DUMP="${1:-$(ls -t backups/db/*.dump | head -1)}"
echo "Restore dari: $DUMP"
docker compose exec -T airflow bash -c \
  "PGPASSWORD=\$DWH_PASSWORD pg_restore -h postgres -U \$DWH_USER -d \$DWH_DB --clean --if-exists --no-owner /opt/sigma/$DUMP"
docker compose exec -T airflow bash -c \
  "PGPASSWORD=\$DWH_PASSWORD psql -h postgres -U \$DWH_USER -d \$DWH_DB -c 'SELECT count(*) AS transaksi FROM dwh.fact_transaksi'"
echo "Selesai. Picu ulang DAG: docker compose exec airflow airflow dags trigger sigma_mart_etl_daily"