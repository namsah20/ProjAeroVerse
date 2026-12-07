import json
from pathlib import Path

import duckdb
import pytest
from factories import make_config
from typer.testing import CliRunner

from aeroverse import cli
from aeroverse.errors import DataError
from aeroverse.ingest.crosscheck import reconcile, render, run_crosscheck
from aeroverse.ingest.summary import render_load_report

HEADER = "year,month,carrier,airport,arr_flights,arr_cancelled,arr_diverted,arr_del15,arr_delay\n"


def flights(root: Path, year: int, month: int, rows: list[tuple]) -> None:
    """Rows are (carrier, destination, cancelled, diverted, late, delay minutes)."""
    path = root / "flights" / f"year={year}" / f"month={month}" / "data.parquet"
    path.parent.mkdir(parents=True)
    values = ", ".join(
        f"('{c}', '{d}', {cx}, {dv}, {late}::BOOLEAN, {minutes}::INTEGER)"
        for c, d, cx, dv, late, minutes in rows
    )
    duckdb.sql(
        f"SELECT * FROM (VALUES {values}) AS t(carrier_code, dest_code, cancelled, diverted, "
        "arr_del15, arr_delay)"
    ).write_parquet(str(path))


@pytest.fixture
def dataset(tmp_path: Path) -> tuple[Path, Path]:
    parquet = tmp_path / "parquet"
    flights(
        parquet,
        2025,
        1,
        [
            ("AA", "JFK", "false", "false", "true", 30),
            ("AA", "JFK", "true", "false", "NULL", "NULL"),
            ("AA", "LAX", "false", "false", "false", -4),
            ("ZZ", "JFK", "false", "false", "false", 0),
        ],
    )
    flights(parquet, 2025, 2, [("AA", "JFK", "false", "false", "false", 1)])
    source = tmp_path / "aggregate.csv"
    source.write_text(
        HEADER
        + "2025,1,AA,JFK,2,1,0,1,30\n"
        + "2025,1,AA,LAX,3,0,0,0,0\n"  # disagrees on the number of flights
        + "2025,1,QX,SEA,7,0,0,1,20\n"  # a carrier the flight files do not have
        + "2025,1,AA,ORD,,,,,\n"  # no measures
        + "2019,1,AA,JFK,9,0,0,0,0\n"  # a month that is not loaded
    )
    return parquet, source


def test_cells_totals_and_coverage_gaps(dataset: tuple[Path, Path]) -> None:
    report = reconcile(*dataset)
    (year,) = report.years
    assert (year.year, year.months, year.cells) == (2025, 1, 2)
    assert year.exact["arr_flights"] == pytest.approx(0.5)
    assert year.exact["arr_cancelled"] == 1.0
    assert year.totals["arr_flights"] == (3.0, 5.0)
    assert year.totals["arr_delay"] == (30.0, 30.0)
    assert year.only_aggregate == {"QX": 7}
    assert year.only_flights == {"ZZ": 1}
    assert report.months_without_reference == 1
    assert report.empty_reference_rows == 1
    text = render(report)
    assert "| 2025 | 1 | 2 | 50.00% | 100.00% |" in text
    assert "| 2025 | QX (7) | ZZ (1) |" in text


def test_a_parquet_copy_of_the_aggregate_works_too(dataset: tuple[Path, Path]) -> None:
    parquet, source = dataset
    copy = source.with_suffix(".parquet")
    duckdb.read_csv(str(source)).write_parquet(str(copy))
    assert reconcile(parquet, copy).match_rate("arr_flights") == pytest.approx(0.5)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (None, "is missing. Download"),
        ("year,month\n2025,1\n", "cannot read cross-check file"),
        (HEADER + "1999,1,AA,JFK,1,0,0,0,0\n", "no carrier-month in common"),
    ],
)
def test_unusable_aggregate_files(
    dataset: tuple[Path, Path], content: str | None, message: str
) -> None:
    parquet, source = dataset
    if content is None:
        source.unlink()
    else:
        source.write_text(content)
    with pytest.raises(DataError, match=message):
        reconcile(parquet, source)


def test_flights_must_have_been_loaded(dataset: tuple[Path, Path], tmp_path: Path) -> None:
    with pytest.raises(DataError, match="run ingest first"):
        reconcile(tmp_path / "empty", dataset[1])


def test_command_writes_the_report(
    dataset: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parquet, source = dataset
    config = make_config(tmp_path)
    paths = config.paths.model_copy(update={"parquet_dir": parquet, "crosscheck_file": source})
    config = config.model_copy(update={"paths": paths})
    _, target = run_crosscheck(config)
    assert target.read_text().startswith("# Cross-check")
    shares = json.loads(target.with_suffix(".json").read_text())
    assert shares["cells"] == 2 and shares["exact"][0] == 0.5
    assert len(shares["measures"]) == len(shares["years"][0]["exact"]) == 5
    monkeypatch.setattr(cli, "load_config", lambda _: config)
    result = CliRunner().invoke(cli.app, ["crosscheck"])
    assert result.exit_code == 0, result.output
    assert "crosscheck: 2 cells, flights agree in 50.00%" in result.output


def test_load_report_adds_up() -> None:
    record = {
        "rows_loaded": 98,
        "rows_quarantined": 1,
        "parse_rejects": 1,
        "errors": {"rule:positive_distance": 1},
        "warnings": {"rule:odd": 3},
    }
    clean = {**record, "rows_quarantined": 0, "parse_rejects": 0, "errors": {}, "warnings": {}}
    text = render_load_report(
        {"flights/year=2025/month=1": record, "flights/year=2025/month=2": clean}
    )
    assert "| flights 2025 | 2 | 198 | 2 | 196 |" in text
    assert "| all | 2 | 198 | 2 | 196 |" in text
    assert "| rule:positive_distance | 1 |" in text
    assert "| unparseable line | 1 |" in text
    assert "| rule:odd | 3 |" in text
    assert "None." in render_load_report({"lookups/airports": clean})
