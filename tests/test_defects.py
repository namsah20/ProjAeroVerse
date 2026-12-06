from pathlib import Path

import duckdb
import pydantic
import pytest
import yaml
from factories import (
    AIRPORTS_CSV,
    LOOKUP_CSV,
    MARKETS_CSV,
    REPO,
    FakeBTS,
    cancelled_row,
    flight_row,
    flights_zip,
    warehouse_config,
)
from typer.testing import CliRunner

from aeroverse import cli
from aeroverse.config import DefectsConfig, RunConfig
from aeroverse.errors import DataError
from aeroverse.ingest.contracts import load_contract, quote_ident
from aeroverse.ingest.defects import (
    DEFECTS,
    DefectReport,
    DefectResult,
    measure,
    render,
    run_defects,
    severity_of,
)
from aeroverse.ingest.download import download_all
from aeroverse.ingest.load import ingest

CONSTANTS = {"_partition_year": 2025, "_partition_month": 1}
AIRLINES = (("DL", 19790), ("AA", 19805), ("OH", 20397))
REFERENCES = {
    name: f"ref_{name}" for name in ("airlines", "airports", "city_markets", "carrier_history")
}


def clean_rows(month: int = 1) -> list[dict]:
    """Real-looking rows of a month of 2025 that the contract has nothing to say about."""
    rows: list[dict] = []
    number = 1000
    for index in range(40):
        code, dot = AIRLINES[index % 3]
        number += 1
        rows.append(
            flight_row(
                month=month,
                day=1 + index % 28,
                Reporting_Airline=code,
                IATA_CODE_Reporting_Airline=code,
                DOT_ID_Reporting_Airline=dot,
                Flight_Number_Reporting_Airline=str(number),
            )
        )
    for index in range(20):
        number += 1
        rows.append(
            flight_row(
                month=month,
                day=1 + index,
                Flight_Number_Reporting_Airline=str(number),
                DepDelay="25.00",
                DepDel15="1.00",
                ArrDelay="30.00",
                ArrDel15="1.00",
                CarrierDelay="30.00",
                WeatherDelay="0.00",
                NASDelay="0.00",
                SecurityDelay="0.00",
                LateAircraftDelay="0.00",
            )
        )
    for index in range(20):
        number += 1
        rows.append(
            cancelled_row(month=month, day=1 + index, Flight_Number_Reporting_Airline=str(number))
        )
    return rows


def database(rows: list[dict]) -> duckdb.DuckDBPyConnection:
    """The table ``base`` that the measurement damages, and the lookups the rules read."""
    con = duckdb.connect()
    columns = list(flight_row())
    definitions = ", ".join(f"{quote_ident(c)} VARCHAR" for c in columns)
    con.execute(f"CREATE TABLE base ({definitions}, _id BIGINT)")
    marks = ", ".join("?" for _ in range(len(columns) + 1))
    con.executemany(
        f"INSERT INTO base VALUES ({marks})",
        [
            [None if row[c] in ("", None) else str(row[c]) for c in columns] + [index]
            for index, row in enumerate(rows)
        ],
    )
    codes = {
        "airlines": [str(dot) for _, dot in AIRLINES],
        "airports": ["12478", "12892"],
        "city_markets": ["31703", "32575"],
        "carrier_history": [code for code, _ in AIRLINES],
    }
    for name, values in codes.items():
        con.execute(f"CREATE TABLE ref_{name} (code VARCHAR)")
        con.executemany(f"INSERT INTO ref_{name} VALUES (?)", [[v] for v in values])
    return con


@pytest.fixture(scope="module")
def results() -> dict[str, DefectResult]:
    contract = load_contract(REPO / "contracts/flights.yaml")
    found = measure(
        database(clean_rows()), contract, CONSTANTS, REFERENCES, rows_per_defect=5, seed=1
    )
    return {r.name: r for r in found}


def test_every_defect_a_rule_is_meant_to_catch_is_caught_by_that_rule(
    results: dict[str, DefectResult],
) -> None:
    assert set(results) == {d.name for d in DEFECTS}
    for result in results.values():
        assert result.damaged == 5, result.name
        if result.severity != "none":
            assert (result.caught, result.by_rule) == (5, 5), result.name


def test_a_refused_defect_is_quarantined_and_a_counted_one_is_not(
    results: dict[str, DefectResult],
) -> None:
    for result in results.values():
        if result.severity == "error":
            assert result.quarantined == 5, result.name
        else:
            assert result.quarantined == 0, result.name


def test_damage_no_row_rule_can_see_gets_through(results: dict[str, DefectResult]) -> None:
    blind = [r for r in results.values() if r.severity == "none"]
    assert {r.name for r in blind} == {
        "day_of_week_wrong",
        "origin_and_destination_swapped",
        "small_delay_shift",
        "another_real_airline",
    }
    assert all(r.caught == 0 for r in blind)


def test_the_measurement_notices_a_contract_that_lost_a_rule() -> None:
    full = load_contract(REPO / "contracts/flights.yaml")
    weaker = full.model_copy(
        update={"row_rules": tuple(r for r in full.row_rules if r.name != "positive_distance")}
    )
    (found,) = measure(
        database(clean_rows()),
        weaker,
        CONSTANTS,
        REFERENCES,
        rows_per_defect=5,
        seed=1,
        defects=tuple(d for d in DEFECTS if d.name == "zero_distance"),
    )
    assert found.caught == 0
    assert found.severity == "none"  # the rule is gone, and so is its severity


def test_the_same_seed_damages_the_same_rows() -> None:
    contract = load_contract(REPO / "contracts/flights.yaml")
    runs = [
        measure(database(clean_rows()), contract, CONSTANTS, REFERENCES, rows_per_defect=4, seed=s)
        for s in (7, 7, 8)
    ]
    assert runs[0] == runs[1]
    assert [r.caught for r in runs[0]] == [r.caught for r in runs[2]]


def test_a_defect_with_no_eligible_row_is_an_error() -> None:
    contract = load_contract(REPO / "contracts/flights.yaml")
    only_completed = [r for r in clean_rows() if r["Cancelled"] == "0.00"]
    with pytest.raises(DataError, match="cancelled_without_a_reason"):
        measure(
            database(only_completed), contract, CONSTANTS, REFERENCES, rows_per_defect=5, seed=1
        )


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("cast:distance", "error"),
        ("required:origin_code", "error"),
        ("rule:positive_distance", "error"),
        ("rule:known_airline_id", "error"),
        ("rule:known_carrier_code", "warn"),
        ("rule:arrival_delay_plausible", "warn"),
        ("unique:exact_duplicate", "error"),
        ("unique:duplicate_flight_key", "warn"),
        ("", "none"),
        ("rule:no_such_rule", "none"),
        ("other:thing", "none"),
    ],
)
def test_severity_follows_the_contract(reason: str, expected: str) -> None:
    assert severity_of(load_contract(REPO / "contracts/flights.yaml"), reason) == expected


def test_settings_are_checked() -> None:
    assert DefectsConfig().rows_per_defect == 100
    assert DefectsConfig(month="2025-01").month == "2025-01"
    for bad in ({"month": "2025-13"}, {"month": "Jan"}, {"sample_rows": 10}, {"extra": 1}):
        with pytest.raises(pydantic.ValidationError):
            DefectsConfig(**bad)
    with pytest.raises(pydantic.ValidationError, match="cannot exceed"):
        DefectsConfig(sample_rows=1000, rows_per_defect=2000)


def test_the_report_names_what_was_missed() -> None:
    found = (
        DefectResult("a", "fine", "rule:r", "error", 10, 10, 10, 10),
        DefectResult("b", "leaky", "rule:s", "warn", 10, 4, 4, 0),
        DefectResult("c", "unseen", "", "none", 10, 0, 0, 0),
    )
    report = DefectReport("2025-01", 1000, 10, 5000, 2, {"rule:s": 3}, 0.005, found)
    assert [r.name for r in report.missed()] == ["b"]
    text = render(report)
    assert "Missed although a rule was meant to catch them" in text
    assert "- b: 4 of 10 (rule:s)" in text
    assert "Defects no rule can see: 1; rows flagged: 0 of 10" in text
    assert "| c | unseen | none | none | 10 | 0% | 0% | 0 |" in text
    assert "0.50%" in text and "- rule:s: 3" in text
    clean = DefectReport("2025-01", 1000, 10, 5000, 0, {}, 0.005, found[:1])
    assert "Missed" not in render(clean)


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory: pytest.TempPathFactory) -> RunConfig:
    config = warehouse_config(tmp_path_factory.mktemp("defects"))
    others = "".join(
        f'"{dot}","{name}"\n'
        for dot, name in ((19790, "Delta Air Lines Inc.: DL"), (19805, "American: AA"))
    )
    files = {
        "https://bts.test/2025_1.zip": flights_zip(clean_rows(1)),
        "https://bts.test/2025_2.zip": flights_zip(clean_rows(2)),
        "https://bts.test/airlines.csv": (LOOKUP_CSV + others).encode(),
        "https://bts.test/airports.csv": AIRPORTS_CSV.encode(),
        "https://bts.test/city_markets.csv": MARKETS_CSV.encode(),
    }
    download_all(config, fetcher=FakeBTS(files), sleep=lambda _: None)
    ingest(config)
    return config


def configured(config: RunConfig, **settings: object) -> RunConfig:
    shown = DefectsConfig.model_construct(
        month="2025-01", sample_rows=1000, rows_per_defect=5, seed=1
    )
    return config.model_copy(update={"defects": shown.model_copy(update=settings)})


def test_a_month_of_the_warehouse_is_measured_and_written(warehouse: RunConfig) -> None:
    contracts = warehouse.paths.contracts_dir / "flights.yaml"
    before = contracts.read_bytes()
    report, target = run_defects(configured(warehouse))
    assert target == warehouse.paths.results_dir / warehouse.name / "defects.md"
    assert report.month == "2025-01" and report.month_rows == 80
    assert report.month_quarantined == 0
    by_name = {r.name: r for r in report.results}
    assert by_name["zero_distance"].by_rule == 5
    assert by_name["wrong_month"].quarantined == 5
    assert target.read_text(encoding="utf-8") == render(report)
    lines = (target.parent / "defects.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "defect,rule,does,damaged,caught,by_rule,quarantined"
    assert len(lines) == len(DEFECTS) + 1
    assert contracts.read_bytes() == before


def test_the_last_loaded_month_is_the_default(warehouse: RunConfig) -> None:
    report, _ = run_defects(configured(warehouse, month=None))
    assert report.month == "2025-02"


def test_a_month_that_is_not_loaded_is_refused(warehouse: RunConfig) -> None:
    with pytest.raises(DataError, match="2019-03 is not one of the months"):
        run_defects(configured(warehouse, month="2019-03"))


def test_the_command_reports_how_many_are_caught(warehouse: RunConfig, tmp_path: Path) -> None:
    raw = yaml.safe_load((warehouse.paths.raw_dir.parent / "run.yaml").read_text())
    raw["defects"] = {"month": "2025-01", "sample_rows": 1000, "rows_per_defect": 10, "seed": 1}
    path = tmp_path / "defects.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    result = CliRunner().invoke(cli.app, ["defects", "--config", str(path)])
    assert result.exit_code == 0, result.output
    # The fixture has no carrier history, so one rule fewer is expected to notice anything.
    assert "defects: 33 kinds of damage; 28 of the 28 that a rule should notice" in result.output
