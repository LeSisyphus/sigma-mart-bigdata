#!/bin/bash
# Membuat database metadata Airflow di server PostgreSQL yang sama (hemat RAM).
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    CREATE DATABASE airflow;
EOSQL