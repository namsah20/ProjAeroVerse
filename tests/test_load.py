import io
import zipfile
from pathlib import Path

import duckdb
import pytest
import yaml
from factories import FakeBTS, cancelled_row, default_files, flight_row, flights_zip, make_config

from aeroverse.config import RunConfig
from aeroverse.errors import DataError
from aeroverse.ingest.download import download_all
from aeroverse.ingest.load import MANIFEST, ingest, read_manifest

JAN = "flights/year=2025/month=1"
FEB = "flights/year=2025/month=2"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    # Spaces and an ampersand, like the real repository path, plus a quote.
    path = tmp_path / "a dir & it's here"
    path.mkdir()
    return path


def _setup(workspace: Path, files: dict[str, bytes] | None = None) -> RunConfig:
    config = make_config(workspace)
    download_all(config, fetcher=FakeBTS(files or default_files()), sleep=lambda _: None)
    return config


def _query(config: RunConfig, sql: str) -> list[tuple]:
    pattern = str(config.paths.parquet_dir / "flights/*/*/*.parquet")
    with duckdb.connect() as con:
        relation = "read_parquet(?, hive_partitioning = true)"
        return con.execute(sql.format(flights=relation), [pattern]).fetchall()


def _set_contract(config: RunConfig, name: str, **changes: object) -> None:
    path = config.paths.contracts_dir / name
    contract = yaml.safe_load(path.read_text())
    contract.update(changes)
    path.write_text(yaml.safe_dump(contract))


def _snapshot(directory: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(directory)): p.read_bytes() for p in directory.rglob("*") if p.is_file()
    }


def test_loads_partitions_and_lookups(workspace: Path) -> None:
    config = _setup(workspace)
    report = ingest(config)
    assert report.built == (JAN, FEB, "lookups/airlines")
    assert (report.rows_loaded, report.rows_quarantined) == (4, 0)
    rows = _query(config, "SELECT year, month, carrier_code, arr_delay FROM {flights} ORDER BY 2")
    assert rows == [(2025, 1, "OH", -4), (2025, 2, "OH", -4)]
    assert (config.paths.parquet_dir / "lookups/airlines.parquet").exists()
    assert not list(config.paths.parquet_dir.parent.glob("parquet.*"))


def test_bad_rows_are_quarantined_and_counted(workspace: Path) -> None:
    files = default_files()
    files["https://bts.test/2025_1.zip"] = flights_zip(
        [flight_row(), cancelled_row(Flight_Number_Reporting_Airline="2"), flight_row(Distance="x")]
    )
    config = _setup(workspace, files)
    _set_contract(config, "flights.yaml", max_quarantine_fraction=0.5)
    report = ingest(config)
    record = report.datasets[JAN]
    assert (record.rows_read, record.rows_loaded, record.rows_quarantined) == (3, 2, 1)
    assert record.errors["cast:distance"] == 1
    assert report.rows_quarantined == 1
    quarantine = config.paths.parquet_dir / "quarantine/flights_year-2025_month-1.parquet"
    with duckdb.connect() as con:
        reasons, distance = con.execute(
            'SELECT reasons, "Distance" FROM read_parquet(?)', [str(quarantine)]
        ).fetchone()
    assert "cast:distance" in reasons
    assert distance == "x"
    assert read_manifest(config.paths.parquet_dir)[JAN].rows_quarantined == 1


def test_unparseable_lines_are_counted(workspace: Path) -> None:
    good = flights_zip([flight_row()])
    with zipfile.ZipFile(io.BytesIO(good)) as archive:
        text = archive.read("On_Time_sample.csv").decode()
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("x.csv", text + "only,three,fields\n")
    files = default_files()
    files["https://bts.test/2025_1.zip"] = payload.getvalue()
    config = _setup(workspace, files)
    _set_contract(config, "flights.yaml", max_quarantine_fraction=0.5)
    record = ingest(config).datasets[JAN]
    assert (record.rows_loaded, record.parse_rejects) == (1, 1)
    assert any(f.endswith("_unparsed.parquet") for f in record.files)


def test_unknown_airline_id_is_quarantined_by_the_reference_rule(workspace: Path) -> None:
    files = default_files()
    files["https://bts.test/2025_1.zip"] = flights_zip(
        [flight_row(), flight_row(Flight_Number_Reporting_Airline="2", DOT_ID_Reporting_Airline=9)]
    )
    config = _setup(workspace, files)
    _set_contract(config, "flights.yaml", max_quarantine_fraction=0.5)
    report = ingest(config)
    assert report.datasets[JAN].errors == {"rule:known_airline_id": 1}
    summary = (config.paths.parquet_dir / "load_report.md").read_text()
    assert "| rule:known_airline_id | 1 |" in summary


def test_changed_lookup_rechecks_the_flights(workspace: Path) -> None:
    config = _setup(workspace)
    ingest(config)
    files = default_files()
    files["https://bts.test/airlines.csv"] += b'"30000","Another Air: ZZ"\n'
    download_all(config, fetcher=FakeBTS(files), repin=True, sleep=lambda _: None)
    assert set(ingest(config).built) == {JAN, FEB, "lookups/airlines"}


def test_latin1_lookup_is_decoded(workspace: Path) -> None:
    files = default_files()
    files["https://bts.test/airlines.csv"] = b'Code,Description\n"20397","Mart\xednez Air"\n'
    config = _setup(workspace, files)
    assert ingest(config).rows_quarantined == 0
    with duckdb.connect() as con:
        path = str(config.paths.parquet_dir / "lookups/airlines.parquet")
        (name,) = con.execute("SELECT description FROM read_parquet(?)", [path]).fetchone()
    assert name == "Mart\u00ednez Air"


def test_rerun_is_a_no_op(workspace: Path) -> None:
    config = _setup(workspace)
    ingest(config)
    before = _snapshot(config.paths.parquet_dir)
    report = ingest(config)
    assert report.built == ()
    assert len(report.reused) == 3
    assert _snapshot(config.paths.parquet_dir) == before


def test_only_changed_inputs_are_rebuilt(workspace: Path) -> None:
    config = _setup(workspace)
    ingest(config)
    _set_contract(config, "lookup.yaml", max_quarantine_fraction=0.9)
    report = ingest(config)
    assert report.built == ("lookups/airlines",)
    assert report.reused == (JAN, FEB)
    assert len(_query(config, "SELECT * FROM {flights}")) == 2


def test_missing_output_is_rebuilt(workspace: Path) -> None:
    config = _setup(workspace)
    ingest(config)
    (config.paths.parquet_dir / JAN / "data.parquet").unlink()
    assert ingest(config).built == (JAN,)


def test_failure_leaves_the_previous_dataset_untouched(workspace: Path) -> None:
    files = default_files()
    config = _setup(workspace, files)
    ingest(config)
    before = _snapshot(config.paths.parquet_dir)
    files["https://bts.test/2025_2.zip"] = flights_zip([flight_row(month=2, Distance="x")])
    download_all(config, repin=True, fetcher=FakeBTS(files), sleep=lambda _: None)
    with pytest.raises(DataError, match="month=2: 1 of 1 rows are bad"):
        ingest(config)
    assert _snapshot(config.paths.parquet_dir) == before
    assert not list(config.paths.parquet_dir.parent.glob("parquet.*"))


def test_nothing_is_published_when_a_raw_file_is_missing(workspace: Path) -> None:
    config = _setup(workspace)
    (config.paths.raw_dir / "flights_2025_02.zip").unlink()
    with pytest.raises(DataError, match="run the data step"):
        ingest(config)
    assert not config.paths.parquet_dir.exists()


def test_refuses_to_replace_a_foreign_directory(workspace: Path) -> None:
    config = _setup(workspace)
    config.paths.parquet_dir.mkdir()
    (config.paths.parquet_dir / "thesis.docx").write_text("keep me")
    with pytest.raises(DataError, match="refusing to replace"):
        ingest(config)
    assert (config.paths.parquet_dir / "thesis.docx").exists()


def test_interrupted_swap_is_recovered(workspace: Path) -> None:
    config = _setup(workspace)
    ingest(config)
    target = config.paths.parquet_dir
    target.rename(target.with_name("parquet.previous"))
    assert ingest(config).built == ()
    assert (target / MANIFEST).exists()


def test_unreadable_manifest_is_reported(workspace: Path) -> None:
    config = _setup(workspace)
    ingest(config)
    (config.paths.parquet_dir / MANIFEST).write_text("{not json")
    with pytest.raises(DataError, match="unreadable"):
        ingest(config)
