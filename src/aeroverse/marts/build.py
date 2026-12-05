"""Build the DuckDB star schema with dbt.

dbt writes into a staging database that replaces the real one only when every model and
data test has passed. Nothing is rebuilt while the inputs are unchanged.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from aeroverse.config import RunConfig
from aeroverse.errors import DataError
from aeroverse.ingest.load import MANIFEST
from aeroverse.logging import get_logger

log = get_logger(__name__)

PROJECT_DIR = Path(__file__).parent
PROJECT_PATTERNS = ("*.yml", "models/**/*.sql", "models/**/*.yml", "seeds/*.csv")


@dataclass(frozen=True)
class MartsReport:
    database: Path
    rebuilt: bool


def _fingerprint(manifest: Path) -> str:
    digest = hashlib.sha256(manifest.read_bytes())
    for path in sorted({p for pattern in PROJECT_PATTERNS for p in PROJECT_DIR.glob(pattern)}):
        digest.update(path.relative_to(PROJECT_DIR).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def state_file(database: Path) -> Path:
    return database.with_name(database.name + ".state.json")


def _is_current(database: Path, fingerprint: str) -> bool:
    try:
        state = json.loads(state_file(database).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return database.exists() and state.get("fingerprint") == fingerprint


def _run_dbt(database: Path, parquet_dir: Path, work: Path) -> None:
    command = [
        sys.executable,
        "-m",
        "dbt.cli.main",
        "--no-use-colors",
        "build",
        "--project-dir",
        str(PROJECT_DIR),
        "--profiles-dir",
        str(PROJECT_DIR),
        "--target-path",
        str(work / "target"),
        "--log-path",
        str(work / "logs"),
        "--vars",
        json.dumps({"parquet_dir": str(parquet_dir.resolve())}),
    ]
    environment = {
        **os.environ,
        "AEROVERSE_DB": str(database),
        "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
    }
    done = subprocess.run(command, env=environment, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        tail = "\n".join((done.stdout + done.stderr).strip().splitlines()[-30:])
        raise DataError(f"dbt build failed; the previous database is unchanged:\n{tail}")


def build_marts(config: RunConfig) -> MartsReport:
    """Bring the star schema up to date with the loaded Parquet data."""
    database = config.paths.database.resolve()
    manifest = config.paths.parquet_dir / MANIFEST
    if not manifest.exists():
        raise DataError(f"no loaded data at {config.paths.parquet_dir}; run the ingest step first")
    fingerprint = _fingerprint(manifest)
    if _is_current(database, fingerprint):
        log.info("marts_up_to_date", extra={"database": database})
        return MartsReport(database, rebuilt=False)

    work = database.with_name(database.name + ".build")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    # Same file name as the target, so that DuckDB gives the catalog the same name.
    staging = work / database.name
    try:
        _run_dbt(staging, config.paths.parquet_dir, work)
        state_file(database).unlink(missing_ok=True)
        staging.replace(database)
        state_file(database).write_text(json.dumps({"fingerprint": fingerprint}) + "\n")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    log.info("marts_built", extra={"database": database, "bytes": database.stat().st_size})
    return MartsReport(database, rebuilt=True)
