"""Load raw files into Parquet partitioned by year and month.

The new dataset is built in a staging directory and swapped into place only after every
file has passed its contract, so a failed run leaves the previous dataset untouched.
Months whose raw file and contract are unchanged are reused rather than rebuilt.
"""

import hashlib
import json
import os
import shutil
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path

import duckdb

from aeroverse.config import RunConfig
from aeroverse.errors import DataError
from aeroverse.ingest.contracts import (
    Contract,
    apply_contract,
    enforce,
    load_contract,
    quote_ident,
    quote_literal,
)
from aeroverse.ingest.download import SourceFile, plan_files, verify_raw
from aeroverse.ingest.summary import render_load_report
from aeroverse.logging import get_logger

log = get_logger(__name__)

# Increase when a change to this module alters the output, so datasets are rebuilt.
LOADER_VERSION = 1
MANIFEST = "manifest.json"
LOAD_REPORT = "load_report.md"
PARTITION_COLUMNS = ("year", "month")  # encoded in the directory names instead


@dataclass(frozen=True)
class DatasetRecord:
    """What was loaded from one raw file, stored in the manifest."""

    raw_file: str
    raw_sha256: str
    fingerprint: str
    files: tuple[str, ...]
    rows_read: int
    rows_loaded: int
    rows_quarantined: int
    parse_rejects: int
    errors: dict[str, int]
    warnings: dict[str, int]


@dataclass(frozen=True)
class IngestReport:
    datasets: dict[str, DatasetRecord]
    built: tuple[str, ...]
    reused: tuple[str, ...]

    @property
    def rows_loaded(self) -> int:
        return sum(record.rows_loaded for record in self.datasets.values())

    @property
    def rows_quarantined(self) -> int:
        return sum(r.rows_quarantined + r.parse_rejects for r in self.datasets.values())


def dataset_name(item: SourceFile) -> str:
    if item.lookup is not None:
        return f"lookups/{item.lookup}"
    return f"flights/year={item.year}/month={item.month}"


def _output_path(item: SourceFile) -> str:
    name = dataset_name(item)
    return f"{name}.parquet" if item.lookup is not None else f"{name}/data.parquet"


def _contract_path(config: RunConfig, item: SourceFile) -> Path:
    return config.paths.contracts_dir / ("lookup.yaml" if item.lookup else "flights.yaml")


def _fingerprint(raw_sha256: str, contract: Contract, reference_sha256: list[str]) -> str:
    parts = [str(LOADER_VERSION), raw_sha256, contract.model_dump_json(), *reference_sha256]
    text = "\n".join(parts)
    return hashlib.sha256(text.encode()).hexdigest()


def read_manifest(directory: Path) -> dict[str, DatasetRecord]:
    path = directory / MANIFEST
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {
            name: DatasetRecord(**{**record, "files": tuple(record["files"])})
            for name, record in raw["datasets"].items()
        }
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise DataError(f"load manifest {path} is unreadable; delete {directory}: {exc}") from exc


def _write_manifest(directory: Path, datasets: dict[str, DatasetRecord]) -> None:
    payload = {"datasets": {name: asdict(datasets[name]) for name in sorted(datasets)}}
    (directory / MANIFEST).write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")


def _extract_csv(archive_path: Path, destination: Path) -> None:
    """Copy the single CSV member to a path we choose (member names are never trusted)."""
    try:
        with zipfile.ZipFile(archive_path) as archive:
            members = [n for n in archive.namelist() if n.lower().endswith(".csv")]
            if len(members) != 1:
                raise DataError(f"{archive_path} should hold one CSV file, found {len(members)}")
            with archive.open(members[0]) as source, destination.open("wb") as target:
                shutil.copyfileobj(source, target, length=1 << 20)
    except (zipfile.BadZipFile, OSError) as exc:
        raise DataError(f"cannot extract {archive_path}: {exc}") from exc


def _copy_to_parquet(con: duckdb.DuckDBPyConnection, query: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY ({query}) TO {quote_literal(path)} (FORMAT parquet, COMPRESSION zstd)")


def _load_references(
    con: duckdb.DuckDBPyConnection, contract: Contract, staging: Path
) -> dict[str, str]:
    """Make the trusted code lists, already checked in this load, available to the rules."""
    tables = {}
    for lookup in contract.lookups_needed:
        path = quote_literal(staging / "lookups" / f"{lookup}.parquet")
        tables[lookup] = f"ref_{lookup}"
        con.execute(f"CREATE TABLE ref_{lookup} AS SELECT trim(code) AS code FROM {path}")
    return tables


def _build(
    item: SourceFile, raw_path: Path, contract: Contract, staging: Path, work: Path
) -> tuple[list[str], dict]:
    """Check one raw file and write its good rows, bad rows and unparseable lines."""
    name = dataset_name(item)
    csv_path = raw_path
    if item.lookup is None:
        csv_path = work / "extract.csv"
        _extract_csv(raw_path, csv_path)
    slug = name.replace("/", "_").replace("=", "-")
    output = _output_path(item)
    files = [output]
    with duckdb.connect(config={"temp_directory": str(work / "spill")}) as con:
        con.execute(
            f"CREATE TABLE raw AS SELECT * FROM read_csv({quote_literal(csv_path)}, "
            "header = true, delim = ',', quote = '\"', all_varchar = true, "
            f"encoding = {quote_literal(contract.encoding)}, "
            "ignore_errors = true, store_rejects = true)"
        )
        (rejects,) = con.execute("SELECT count(DISTINCT line) FROM reject_errors").fetchone()
        constants = (
            None if item.lookup else {"_partition_year": item.year, "_partition_month": item.month}
        )
        references = _load_references(con, contract, staging)
        result = apply_contract(con, contract, "raw", constants, references)
        enforce(contract, result, name, parse_rejects=rejects)

        columns = [
            quote_ident(c.name)
            for c in contract.columns
            if item.lookup or c.name not in PARTITION_COLUMNS
        ]
        _copy_to_parquet(
            con,
            f"SELECT {', '.join(columns)} FROM staged WHERE _errors = '' ORDER BY _row",
            staging / output,
        )
        if result.rows_quarantined:
            files.append(f"quarantine/{slug}.parquet")
            _copy_to_parquet(
                con,
                "SELECT s._errors AS reasons, r.* FROM raw AS r JOIN staged AS s "
                "ON r.rowid = s._row WHERE s._errors <> '' ORDER BY s._row",
                staging / files[-1],
            )
        if rejects:
            files.append(f"quarantine/{slug}_unparsed.parquet")
            _copy_to_parquet(
                con,
                "SELECT line, error_type, error_message, csv_line FROM reject_errors ORDER BY line",
                staging / files[-1],
            )
    if item.lookup is None:
        csv_path.unlink()
    counts = {**asdict(result), "parse_rejects": rejects}
    return files, counts


def _link_or_copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def _recover(target: Path, previous: Path) -> None:
    """Undo a swap that was interrupted between its two renames."""
    if previous.exists() and not target.exists():
        previous.rename(target)


def ingest(config: RunConfig) -> IngestReport:
    """Bring the Parquet dataset up to date with the verified raw files."""
    target = config.paths.parquet_dir
    staging = target.with_name(target.name + ".staging")
    previous = target.with_name(target.name + ".previous")
    _recover(target, previous)
    if target.exists() and any(target.iterdir()) and not (target / MANIFEST).exists():
        raise DataError(f"refusing to replace {target}: it was not created by the ingest step")

    checksums = verify_raw(config)  # every file is checked before anything is converted
    # Lookups come first: the flight rules check codes against them.
    items = sorted(plan_files(config.source), key=lambda item: item.lookup is None)
    contracts = {item.name: load_contract(_contract_path(config, item)) for item in items}
    lookups = {item.lookup: item.name for item in items if item.lookup is not None}
    fingerprints = {}
    for item in items:
        contract = contracts[item.name]
        unknown = sorted(set(contract.lookups_needed) - set(lookups))
        if unknown:
            raise DataError(f"contract {contract.name} needs unconfigured lookups: {unknown}")
        reference = [checksums[lookups[name]] for name in contract.lookups_needed]
        fingerprints[item.name] = _fingerprint(checksums[item.name], contract, reference)

    old = read_manifest(target)
    reusable = {
        name: record
        for name, record in old.items()
        if all((target / file).exists() for file in record.files)
    }
    current = {
        dataset_name(item): reusable[dataset_name(item)]
        for item in items
        if dataset_name(item) in reusable
        and reusable[dataset_name(item)].fingerprint == fingerprints[item.name]
    }
    if len(current) == len(items) == len(old):
        log.info("ingest_up_to_date", extra={"datasets": len(current)})
        return IngestReport(current, built=(), reused=tuple(sorted(current)))

    shutil.rmtree(staging, ignore_errors=True)
    work = staging / ".work"
    work.mkdir(parents=True)
    records: dict[str, DatasetRecord] = {}
    built: list[str] = []
    try:
        for item in items:
            name = dataset_name(item)
            if name in current:
                for file in current[name].files:
                    _link_or_copy(target / file, staging / file)
                records[name] = current[name]
                continue
            contract = contracts[item.name]
            raw_path = config.paths.raw_dir / item.name
            files, counts = _build(item, raw_path, contract, staging, work)
            records[name] = DatasetRecord(
                raw_file=item.name,
                raw_sha256=checksums[item.name],
                fingerprint=fingerprints[item.name],
                files=tuple(files),
                **counts,
            )
            built.append(name)
            log.info(
                "dataset_loaded",
                extra={
                    "dataset": name,
                    "rows": counts["rows_loaded"],
                    "quarantined": counts["rows_quarantined"] + counts["parse_rejects"],
                },
            )
        shutil.rmtree(work)
        _write_manifest(staging, records)
        summary = render_load_report({name: asdict(record) for name, record in records.items()})
        (staging / LOAD_REPORT).write_text(summary, encoding="utf-8")
    except duckdb.Error as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise DataError(f"load failed; the previous dataset is unchanged: {exc}") from exc
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    shutil.rmtree(previous, ignore_errors=True)
    if target.exists():
        target.rename(previous)
    staging.rename(target)
    shutil.rmtree(previous, ignore_errors=True)
    reused = tuple(sorted(set(records) - set(built)))
    planned = [dataset_name(item) for item in plan_files(config.source)]
    return IngestReport(records, built=tuple(n for n in planned if n in built), reused=reused)
