from pathlib import Path

import duckdb
import pytest
import yaml
from factories import REPO, cancelled_row, flight_row

from aeroverse.errors import DataError
from aeroverse.ingest.contracts import (
    Contract,
    apply_contract,
    enforce,
    load_contract,
    quote_ident,
)

PARTITION = {"_partition_year": 2025, "_partition_month": 1}


@pytest.fixture
def flights() -> Contract:
    # Reference rules need lookup tables; they have tests of their own.
    contract = load_contract(REPO / "contracts/flights.yaml")
    return contract.model_copy(update={"reference_rules": ()})


def _check(rows: list[dict], contract: Contract):
    con = duckdb.connect()
    columns = list(flight_row())
    definitions = ", ".join(quote_ident(c) + " VARCHAR" for c in columns)
    con.execute(f"CREATE TABLE raw ({definitions})")
    placeholders = ", ".join("?" for _ in columns)
    con.executemany(
        f"INSERT INTO raw VALUES ({placeholders})", [[str(r[c]) for c in columns] for r in rows]
    )
    return con, apply_contract(con, contract, "raw", PARTITION)


def test_valid_rows_are_typed_and_loaded(flights: Contract) -> None:
    con, result = _check(
        [flight_row(), cancelled_row(Flight_Number_Reporting_Airline="2")], flights
    )
    assert (result.rows_loaded, result.rows_quarantined) == (2, 0)
    assert result.errors == result.warnings == {}
    row = con.execute(
        "SELECT arr_delay, arr_del15, cancelled, cancellation_code FROM staged ORDER BY _row"
    ).fetchall()
    assert row == [(-4, False, False, None), (None, None, True, "B")]


def test_cancelled_flight_may_still_have_a_departure_delay(flights: Contract) -> None:
    _, result = _check([cancelled_row(DepDelay="40.00", DepDel15="1.00", DepTime="0740")], flights)
    assert result.rows_quarantined == 0


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"Distance": "far"}, "cast:distance"),
        ({"Distance": "12.50"}, "cast:distance"),
        ({"Cancelled": "2.00"}, "cast:cancelled"),
        ({"Reporting_Airline": ""}, "required:carrier_code"),
        ({"Month": 2}, "rule:matches_file_month"),
        ({"FlightDate": "2025-01-06"}, "rule:date_parts_match"),
        ({"CRSDepTime": "2575"}, "rule:scheduled_times_are_hhmm"),
        ({"CancellationCode": "B"}, "rule:cancellation_code_iff_cancelled"),
        ({"ArrDelay": "", "ArrDel15": ""}, "rule:arrival_delay_only_when_completed"),
        ({"ArrDelay": "30.00"}, "rule:arr_del15_matches_delay"),
        ({"ArrDel15": ""}, "rule:arr_del15_matches_delay"),
        ({"Distance": "0.00"}, "rule:positive_distance"),
    ],
)
def test_bad_rows_are_quarantined_with_a_reason(
    flights: Contract, overrides: dict, reason: str
) -> None:
    good = flight_row(Flight_Number_Reporting_Airline="9")
    _, result = _check([good, flight_row(**overrides)], flights)
    assert (result.rows_loaded, result.rows_quarantined) == (1, 1)
    assert reason in result.errors


def test_cancelled_without_a_code_is_not_silently_accepted(flights: Contract) -> None:
    _, result = _check([cancelled_row(CancellationCode="")], flights)
    assert result.errors == {"rule:cancellation_code_iff_cancelled": 1}


def test_exact_duplicates_keep_one_copy_and_key_duplicates_only_warn(flights: Contract) -> None:
    _, result = _check([flight_row(), flight_row(), flight_row(Tail_Number="N200BB")], flights)
    assert (result.rows_loaded, result.rows_quarantined) == (2, 1)
    assert result.errors == {"unique:exact_duplicate": 1}
    assert result.warnings == {"unique:duplicate_flight_key": 2}


def test_warnings_keep_the_row(flights: Contract) -> None:
    late = flight_row(ArrDelay="30.00", ArrDel15="1.00")
    _, result = _check([late], flights)
    assert result.rows_loaded == 1
    assert result.warnings == {"rule:late_arrivals_report_causes": 1}


def test_enforce_limits(flights: Contract) -> None:
    _, result = _check([flight_row(), flight_row(Distance="0.00")], flights)
    with pytest.raises(DataError, match=r"jan: 1 of 2 rows are bad.*positive_distance=1"):
        enforce(flights, result, "jan")
    lenient = flights.model_copy(update={"max_quarantine_fraction": 1.0})
    with pytest.raises(DataError, match="only 1 good rows"):
        enforce(lenient, result, "jan")
    enforce(lenient.model_copy(update={"min_rows": 1}), result, "jan")


def test_missing_source_column_is_reported(flights: Contract) -> None:
    con = duckdb.connect()
    con.execute('CREATE TABLE raw ("Year" VARCHAR)')
    with pytest.raises(DataError, match="source columns missing: Month"):
        apply_contract(con, flights, "raw", PARTITION)


def _write(tmp_path: Path, **changes: object) -> Path:
    raw = yaml.safe_load((REPO / "contracts/lookup.yaml").read_text())
    raw.update(changes)
    path = tmp_path / "lookup.yaml"
    path.write_text(yaml.safe_dump(raw))
    return path


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"unique_rules": [{"name": "k", "columns": ["nope"]}]}, "unknown columns: nope"),
        ({"row_rules": [{"name": "exact_duplicate", "expr": "true"}]}, "duplicate rule names"),
        ({"surprise": 1}, "surprise"),
    ],
)
def test_invalid_contract_is_rejected(tmp_path: Path, changes: dict, message: str) -> None:
    with pytest.raises(DataError, match=message):
        load_contract(_write(tmp_path, **changes))


def test_broken_rule_names_the_rule(tmp_path: Path) -> None:
    path = _write(tmp_path, row_rules=[{"name": "typo", "expr": "no_such_column > 1"}])
    con = duckdb.connect()
    con.execute('CREATE TABLE raw ("Code" VARCHAR, "Description" VARCHAR)')
    with pytest.raises(DataError, match="rule typo"):
        apply_contract(con, load_contract(path), "raw")


@pytest.mark.parametrize(("severity", "quarantined"), [("error", 1), ("warn", 0)])
def test_reference_rule_checks_codes_against_a_trusted_list(
    severity: str, quarantined: int
) -> None:
    contract = Contract.model_validate(
        {
            "name": "t",
            "min_rows": 0,
            "max_quarantine_fraction": 1,
            "columns": [{"name": "airport", "source": "Airport", "type": "integer"}],
            "reference_rules": [
                {"name": "known", "column": "airport", "lookup": "airports", "severity": severity}
            ],
        }
    )
    con = duckdb.connect()
    con.execute("CREATE TABLE raw (Airport VARCHAR)")
    con.execute("INSERT INTO raw VALUES ('1'), ('99'), (NULL)")
    con.execute("CREATE TABLE trusted AS SELECT '1' AS code")
    result = apply_contract(con, contract, "raw", references={"airports": "trusted"})
    assert result.rows_quarantined == quarantined
    assert {**result.errors, **result.warnings} == {"rule:known": 1}
    with pytest.raises(DataError, match="needs the lookup 'airports'"):
        apply_contract(con, contract, "raw")


def test_reference_rule_must_name_a_declared_column() -> None:
    with pytest.raises(ValueError, match="unknown columns: missing"):
        Contract.model_validate(
            {
                "name": "t",
                "min_rows": 0,
                "max_quarantine_fraction": 1,
                "columns": [{"name": "a", "source": "A", "type": "text"}],
                "reference_rules": [{"name": "r", "column": "missing", "lookup": "x"}],
            }
        )


@pytest.mark.parametrize(
    ("overrides", "warning"),
    [
        ({"ActualElapsedTime": "0.00", "AirTime": ""}, "rule:arrival_after_departure"),
        ({"AirTime": "400.00"}, "rule:air_time_within_elapsed"),
    ],
)
def test_duration_rules_warn_but_keep_the_row(overrides: dict, warning: str) -> None:
    contract = load_contract(REPO / "contracts/flights.yaml").model_copy(
        update={"reference_rules": ()}
    )
    _, result = _check([flight_row(**overrides)], contract)
    assert result.rows_loaded == 1
    assert result.warnings == {warning: 1}
