"""Menjalankan pipeline tanpa Airflow (untuk uji lokal / reprocessing manual).

Contoh:
    python scripts/run_pipeline.py --init          # buat skema database
    python scripts/run_pipeline.py                 # ingest file baru -> ... -> mart
    python scripts/run_pipeline.py --full          # proses ulang seluruh raw zone
    python scripts/run_pipeline.py --ml            # latih model + forecast
"""
import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sigmamart import gender, ingest, ml, pipeline 


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--ml", action="store_true")
    ap.add_argument("--skip-api", action="store_true")
    a = ap.parse_args()
    if a.init:
        pipeline.init_db()
    batch = pipeline.new_batch_id("cli")
    new_files = ingest.ingest_credibook(batch)
    ingest.ingest_static_external(batch)
    if not a.skip_api:
        ingest.ingest_weather_api(batch, date(2024, 8, 30), date.today() - timedelta(days=2))
    stats = pipeline.transform_and_stage(batch, None if a.full else new_files, full=a.full)
    pipeline.quality_gate(batch, stats)
    if not stats.get("skipped"):
        pipeline.load_dwh(batch)
        pipeline.refresh_marts(batch)
        print(pipeline.validate_dwh(batch).to_string(index=False))
    print("Estimasi gender:", gender.run(batch))
    if a.ml:
        print(ml.train_and_forecast(batch))
    print("Batch selesai:", batch)


if __name__ == "__main__":
    main()