"""Backup & restore (disaster recovery).

- Database : pg_dump format custom (-Fc) -> backups/db/ (folder host, di luar volume Docker DB)
- Raw zone : salinan raw/ data lake -> backups/raw/ (mirror; file yang sudah ada dilewati)
Retensi    : 7 dump harian terakhir + 4 dump hari Minggu terakhir.
Restore    : scripts/restore.sh <file.dump>, lalu pipeline dapat dijalankan ulang (idempoten).
"""
from __future__ import annotations

import os
import subprocess
from datetime import datetime
from pathlib import Path

from . import config
from .audit import log, task_log
from .lake import get_lake


def backup_database(batch_id: str) -> str:
    out_dir = config.BACKUP_DIR / "db"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"sigma_dwh_{datetime.now():%Y%m%d_%H%M%S}.dump"
    env = dict(os.environ, PGPASSWORD=config.DWH_PASSWORD)
    with task_log(batch_id, "backup_database") as stat:
        subprocess.run(["pg_dump", "-h", config.DWH_HOST, "-p", str(config.DWH_PORT), "-U", config.DWH_USER,
                        "-d", config.DWH_DB, "-Fc", "-f", str(target)], check=True, env=env)
        stat["rows_out"] = target.stat().st_size
        stat["message"] = f"{target.name} ({target.stat().st_size / 1e6:.1f} MB)"
        apply_retention(out_dir)
    return str(target)


def apply_retention(folder: Path, daily: int = 7, weekly: int = 4) -> list[str]:
    dumps = sorted(folder.glob("sigma_dwh_*.dump"), reverse=True)
    keep = set(dumps[:daily])
    sundays = [d for d in dumps if datetime.strptime(d.stem.split("_")[2], "%Y%m%d").weekday() == 6]
    keep |= set(sundays[:weekly])
    removed = []
    for d in dumps:
        if d not in keep:
            d.unlink()
            removed.append(d.name)
    if removed:
        log.info("Retensi backup: hapus %s", removed)
    return removed


def backup_raw_zone(batch_id: str) -> int:
    lake, out_dir, copied = get_lake(), config.BACKUP_DIR / "raw", 0
    with task_log(batch_id, "backup_raw_zone") as stat:
        for key in lake.list("raw/"):
            target = out_dir / key
            if target.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(lake.get(key))
            copied += 1
        stat["rows_out"] = copied
    return copied