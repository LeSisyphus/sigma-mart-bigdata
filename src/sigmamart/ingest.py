"""Data ingestion: sumber -> raw zone data lake (file asli, tanpa diubah).

Setiap file dicatat di audit.ingest_manifest dengan hash SHA-256 sehingga:
- file yang sama tidak di-ingest dua kali (idempoten),
- isi raw zone bisa diaudit dan diproses ulang kapan saja.
"""
from __future__ import annotations

import hashlib
import io
import json
import time
from datetime import date, datetime, timedelta

import pandas as pd

from . import config
from .audit import log, task_log
from .db import get_db, lit
from .lake import get_lake


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _known_hashes() -> set[str]:
    df = get_db().query_df("SELECT sha256 FROM audit.ingest_manifest")
    return set(df["sha256"]) if not df.empty else set()


def _register(sha, source, fname, key, size, n_rows, batch_id):
    get_db().execute(
        "INSERT INTO audit.ingest_manifest (sha256, source_system, file_name, lake_key, size_bytes, n_rows, batch_id) "
        f"VALUES ({lit(sha)}, {lit(source)}, {lit(fname)}, {lit(key)}, {size}, {lit(n_rows)}, {lit(batch_id)}) "
        "ON CONFLICT (sha256) DO NOTHING")


def ingest_credibook(batch_id: str) -> list[str]:
    """Upload ekspor Excel CrediBook baru dari folder inbox ke raw/credibook/."""
    lake, known, new_keys = get_lake(), _known_hashes(), []
    files = sorted(config.SOURCE_CREDIBOOK.glob("*.xlsx"))
    with task_log(batch_id, "ingest_credibook") as stat:
        stat["rows_in"] = len(files)
        for f in files:
            data = f.read_bytes()
            sha = _sha256(data)
            if sha in known:
                continue
            n_rows = len(pd.read_excel(io.BytesIO(data), sheet_name=0))
            key = f"raw/credibook/ingest_date={date.today():%Y-%m-%d}/{f.name}"
            lake.put(key, data, {"sha256": sha, "source": "CrediBook export", "batch_id": batch_id,
                                 "ingested_at": datetime.now().isoformat(timespec="seconds")})
            _register(sha, "credibook", f.name, key, len(data), n_rows, batch_id)
            new_keys.append(key)
            log.info("Ingest %s -> %s (%d baris)", f.name, key, n_rows)
        stat["rows_out"] = len(new_keys)
        stat["message"] = f"{len(new_keys)} file baru, {len(files) - len(new_keys)} sudah pernah di-ingest"
    return new_keys


def ingest_static_external(batch_id: str) -> list[str]:
    """Upload file eksternal berbasis file (kalender libur, arsip cuaca awal) ke raw zone."""
    lake, known, new_keys = get_lake(), _known_hashes(), []
    mapping = {"hari_libur": "hari_libur", "open_meteo": "open_meteo",
               "customer_shopping": "customer_shopping", "supermarket_sales": "supermarket_sales",
               "gats": "gats"}
    with task_log(batch_id, "ingest_external_files") as stat:
        files = sorted(config.SOURCE_EXTERNAL.glob("*.csv"))
        stat["rows_in"] = len(files)
        for f in files:
            source = next((v for k, v in mapping.items() if f.name.startswith(k)), "lainnya")
            data = f.read_bytes()
            sha = _sha256(data)
            if sha in known:
                continue
            key = f"raw/{source}/ingest_date={date.today():%Y-%m-%d}/{f.name}"
            lake.put(key, data, {"sha256": sha, "source": source, "batch_id": batch_id})
            _register(sha, source, f.name, key, len(data), data.count(b"\n"), batch_id)
            new_keys.append(key)
        stat["rows_out"] = len(new_keys)
    return new_keys


def _weather_covered_dates() -> set[date]:
    """Tanggal yang sudah punya data cuaca harian di raw zone."""
    from .transform import parse_weather_raw   # import lokal agar tidak melingkar
    lake, covered = get_lake(), set()
    for key in lake.list("raw/open_meteo/"):
        df = parse_weather_raw(lake.get(key), key)
        covered |= set(df["tanggal"])
    return covered


def _fetch_open_meteo(start: date, end: date, retries: int = 3) -> bytes:
    import requests
    params = {"latitude": config.LATITUDE, "longitude": config.LONGITUDE,
              "start_date": f"{start:%Y-%m-%d}", "end_date": f"{end:%Y-%m-%d}",
              "daily": "weather_code,temperature_2m_mean,temperature_2m_min,temperature_2m_max,precipitation_hours",
              "timezone": config.TIMEZONE}
    last = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(config.OPEN_METEO_URL, params=params, timeout=30)
            resp.raise_for_status()
            return resp.content
        except Exception as exc:
            last = exc
            wait = 2 ** attempt
            log.warning("API Open-Meteo gagal (percobaan %d/%d): %s; coba lagi %d dtk", attempt, retries, exc, wait)
            time.sleep(wait)
    raise ConnectionError(f"Open-Meteo tidak bisa diakses setelah {retries} percobaan: {last}")


def ingest_weather_api(batch_id: str, start: date, end: date) -> list[str]:
    """Ambil cuaca harian dari API Open-Meteo untuk tanggal yang belum ada (incremental).

    Cuaca adalah data pengaya (enrichment). Bila API gagal setelah retry, task ditandai WARNING
    dan pipeline tetap berjalan memakai data cuaca yang sudah ada; tanggal kosong diisi saat run berikutnya.
    """
    lake, new_keys = get_lake(), []
    end = min(end, date.today() - timedelta(days=2))   # arsip Open-Meteo tertinggal +/-2 hari
    with task_log(batch_id, "ingest_weather_api") as stat:
        covered = _weather_covered_dates()
        missing = sorted({start + timedelta(days=i) for i in range((end - start).days + 1)} - covered)
        stat["rows_in"] = len(missing)
        if not missing:
            stat["message"] = "Cuaca sudah lengkap, tidak ada request API"
            return new_keys
        # kelompokkan tanggal hilang menjadi rentang berurutan agar request seminimal mungkin
        ranges, run = [], [missing[0]]
        for d in missing[1:]:
            if (d - run[-1]).days == 1:
                run.append(d)
            else:
                ranges.append((run[0], run[-1]))
                run = [d]
        ranges.append((run[0], run[-1]))
        fetched = 0
        for a, b in ranges:  
            try:
                payload = _fetch_open_meteo(a, b)
            except ConnectionError as exc:
                stat["status"], stat["message"] = "WARNING", f"{exc}. Lanjut dengan data cuaca yang ada."
                log.warning(stat["message"])
                return new_keys
            body = json.loads(payload)
            key = f"raw/open_meteo/ingest_date={date.today():%Y-%m-%d}/archive_{a:%Y%m%d}_{b:%Y%m%d}.json"
            lake.put(key, payload, {"source": "open-meteo archive API", "batch_id": batch_id})
            n = len(body.get("daily", {}).get("time", []))
            _register(_sha256(payload), "open_meteo", key.rsplit("/", 1)[1], key, len(payload), n, batch_id)
            new_keys.append(key)
            fetched += n
        stat["rows_out"] = fetched
        stat["message"] = f"{len(ranges)} request API, {fetched} hari cuaca baru"
    return new_keys