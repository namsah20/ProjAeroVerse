"""Break real flight rows on purpose and count how many of them the data contracts catch.

A contract that passes real data proves little: it might pass anything. Here one month of real
flights, none of which the contract flags, is copied once per defect. In each copy a fixed number
of rows is damaged in one known way (a wrong month, a flipped flag, an airport the lookup does
not list, a duplicate), and the contract runs over the copy. A defect is caught when its rows end
up quarantined or carry a warning, and caught by its rule when that rule's name is among the
reasons. Some defects no row-level rule could see are in the list on purpose: they show the limit
of the contract, which only a comparison with an independent publication can overcome.

The contracts, the lookups and the real month are read, never written.
"""

import csv
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

from aeroverse.config import RunConfig
from aeroverse.errors import DataError
from aeroverse.ingest.contracts import (
    Contract,
    apply_contract,
    load_contract,
    quote_ident,
    quote_literal,
)
from aeroverse.ingest.download import verify_raw
from aeroverse.ingest.load import extract_csv, load_references
from aeroverse.logging import get_logger

log = get_logger(__name__)

COMPLETED = "Cancelled = '0.00' AND Diverted = '0.00'"
CANCELLED = "Cancelled = '1.00'"
NO_RULE = ""


@dataclass(frozen=True)
class Defect:
    """One way of damaging a row, and the rule that ought to notice."""

    name: str
    story: str
    expected: str  # the reason a contract gives, such as "rule:positive_distance"; "" for none
    where: str  # which real rows may be damaged: a SQL condition over the raw text columns
    changes: Mapping[str, str] = field(default_factory=dict)  # column -> SQL over the old row
    copies: bool = False  # damage an added copy of the row instead of the row itself


def _plus(column: str, amount: int) -> str:
    return f"CAST(CAST({column} AS DOUBLE) + {amount} AS VARCHAR)"


def _flipped(column: str) -> str:
    return f"CASE {column} WHEN '1.00' THEN '0.00' ELSE '1.00' END"


_OTHER = "CASE Reporting_Airline WHEN 'DL' THEN {} ELSE {} END"

DEFECTS: tuple[Defect, ...] = (
    # Rows the contract should refuse.
    Defect(
        "wrong_month",
        "The month disagrees with the file the row came from",
        "rule:matches_file_month",
        "true",
        {"Month": "CAST((CAST(Month AS INTEGER) % 12) + 1 AS VARCHAR)"},
    ),
    Defect(
        "day_of_month_off",
        "The day of the month disagrees with the date",
        "rule:date_parts_match",
        "true",
        {"DayofMonth": "CAST((CAST(DayofMonth AS INTEGER) % 28) + 1 AS VARCHAR)"},
    ),
    Defect(
        "date_not_a_date",
        "The flight date is not a date",
        "cast:flight_date",
        "true",
        {"FlightDate": "'2025-13-45'"},
    ),
    Defect(
        "time_not_hhmm",
        "A scheduled time is not a clock time",
        "rule:scheduled_times_are_hhmm",
        "true",
        {"CRSDepTime": "'2575'"},
    ),
    Defect(
        "cancelled_without_a_reason",
        "A cancelled flight has no cancellation code",
        "rule:cancellation_code_iff_cancelled",
        CANCELLED,
        {"CancellationCode": "NULL"},
    ),
    Defect(
        "reason_on_a_flown_flight",
        "A flight that flew has a cancellation code",
        "rule:cancellation_code_iff_cancelled",
        COMPLETED,
        {"CancellationCode": "'B'"},
    ),
    Defect(
        "unknown_cancellation_code",
        "A cancellation code is not A, B, C or D",
        "rule:cancellation_code_iff_cancelled",
        CANCELLED,
        {"CancellationCode": "'Z'"},
    ),
    Defect(
        "cancelled_and_diverted",
        "A flight is both cancelled and diverted",
        "rule:not_both_cancelled_and_diverted",
        CANCELLED,
        {"Diverted": "'1.00'"},
    ),
    Defect(
        "arrival_delay_missing",
        "A flight that landed has no arrival delay",
        "rule:arrival_delay_only_when_completed",
        COMPLETED,
        {"ArrDelay": "NULL"},
    ),
    Defect(
        "arrival_delay_on_a_cancelled_flight",
        "A cancelled flight has an arrival delay",
        "rule:arrival_delay_only_when_completed",
        CANCELLED,
        {"ArrDelay": "'5.00'"},
    ),
    Defect(
        "late_flag_flipped",
        "The 15-minute arrival flag contradicts the arrival delay",
        "rule:arr_del15_matches_delay",
        COMPLETED,
        {"ArrDel15": _flipped("ArrDel15")},
    ),
    Defect(
        "departure_flag_flipped",
        "The 15-minute departure flag contradicts the departure delay",
        "rule:dep_del15_matches_delay",
        f"{COMPLETED} AND DepDel15 IS NOT NULL",
        {"DepDel15": _flipped("DepDel15")},
    ),
    Defect(
        "zero_distance",
        "A flight covers no distance",
        "rule:positive_distance",
        "true",
        {"Distance": "'0.00'"},
    ),
    Defect(
        "text_in_a_number",
        "An arrival delay is text",
        "cast:arr_delay",
        COMPLETED,
        {"ArrDelay": "'n/a'"},
    ),
    Defect(
        "fraction_in_a_whole_number",
        "A distance in whole miles has a fraction",
        "cast:distance",
        "true",
        {"Distance": "'412.50'"},
    ),
    Defect(
        "origin_missing",
        "The origin airport code is missing",
        "required:origin_code",
        "true",
        {"Origin": "NULL"},
    ),
    Defect(
        "unknown_airline_id",
        "The airline id is not in the airlines lookup",
        "rule:known_airline_id",
        "true",
        {"DOT_ID_Reporting_Airline": "'99999'"},
    ),
    Defect(
        "unknown_airport_id",
        "The origin airport id is not in the airports lookup",
        "rule:known_origin_airport",
        "true",
        {"OriginAirportID": "'88888'"},
    ),
    Defect(
        "row_repeated", "A whole row appears twice", "unique:exact_duplicate", "true", copies=True
    ),
    # Rows the contract keeps and counts.
    Defect(
        "flight_repeated_with_another_tail",
        "The same flight appears twice, the second time with another aircraft",
        "unique:duplicate_flight_key",
        "true",
        {"Tail_Number": "'N000ZZ'"},
        copies=True,
    ),
    Defect(
        "delay_causes_do_not_add_up",
        "The five delay causes do not sum to the arrival delay",
        "rule:delay_causes_sum_to_arrival_delay",
        f"{COMPLETED} AND CarrierDelay IS NOT NULL",
        {"CarrierDelay": _plus("CarrierDelay", 10)},
    ),
    Defect(
        "late_arrival_without_causes",
        "A late arrival has no delay causes",
        "rule:late_arrivals_report_causes",
        f"{COMPLETED} AND ArrDel15 = '1.00' AND CarrierDelay IS NOT NULL",
        {
            "CarrierDelay": "NULL",
            "WeatherDelay": "NULL",
            "NASDelay": "NULL",
            "SecurityDelay": "NULL",
            "LateAircraftDelay": "NULL",
        },
    ),
    Defect(
        "scheduled_duration_impossible",
        "The scheduled duration is five minutes",
        "rule:scheduled_duration_plausible",
        "true",
        {"CRSElapsedTime": "'5.00'"},
    ),
    Defect(
        "arrival_delay_implausible",
        "An arrival is nearly seven days late, with the flag set to match",
        "rule:arrival_delay_plausible",
        COMPLETED,
        {"ArrDelay": "'9999.00'", "ArrDel15": "'1.00'"},
    ),
    Defect(
        "flies_to_where_it_started",
        "Origin and destination are the same airport",
        "rule:origin_differs_from_destination",
        "true",
        {"DestAirportID": "OriginAirportID"},
    ),
    Defect(
        "negative_elapsed_time",
        "The elapsed time is negative",
        "rule:arrival_after_departure",
        f"{COMPLETED} AND ActualElapsedTime IS NOT NULL",
        {"ActualElapsedTime": "'-30.00'"},
    ),
    Defect(
        "air_time_over_elapsed_time",
        "The time in the air exceeds the time elapsed",
        "rule:air_time_within_elapsed",
        f"{COMPLETED} AND AirTime IS NOT NULL AND ActualElapsedTime IS NOT NULL",
        {"AirTime": _plus("ActualElapsedTime", 50)},
    ),
    Defect(
        "unknown_city_market",
        "The origin city market is not in the lookup",
        "rule:known_origin_city_market",
        "true",
        {"OriginCityMarketID": "'88888'"},
    ),
    Defect(
        "unknown_carrier_code",
        "The carrier code is not in the carrier history",
        "rule:known_carrier_code",
        "true",
        {"Reporting_Airline": "'ZZ'"},
    ),
    # Damage no row-level rule can see.
    Defect(
        "day_of_week_wrong",
        "The day of the week disagrees with the date",
        NO_RULE,
        "true",
        {"DayOfWeek": "CAST((CAST(DayOfWeek AS INTEGER) % 7) + 1 AS VARCHAR)"},
    ),
    Defect(
        "origin_and_destination_swapped",
        "The two airports are swapped, each consistent in itself",
        NO_RULE,
        "true",
        {
            "OriginAirportID": "DestAirportID",
            "DestAirportID": "OriginAirportID",
            "OriginCityMarketID": "DestCityMarketID",
            "DestCityMarketID": "OriginCityMarketID",
            "Origin": "Dest",
            "Dest": "Origin",
            "OriginCityName": "DestCityName",
            "DestCityName": "OriginCityName",
            "OriginState": "DestState",
            "DestState": "OriginState",
            "OriginStateName": "DestStateName",
            "DestStateName": "OriginStateName",
        },
    ),
    Defect(
        "small_delay_shift",
        "An on-time arrival is recorded five minutes later and is still on time",
        NO_RULE,
        f"{COMPLETED} AND CAST(ArrDelay AS DOUBLE) BETWEEN -30 AND 5",
        {"ArrDelay": _plus("ArrDelay", 5)},
    ),
    Defect(
        "another_real_airline",
        "The row belongs to another airline that the lookup lists",
        NO_RULE,
        "Reporting_Airline IN ('DL', 'AA')",
        {
            "Reporting_Airline": _OTHER.format("'AA'", "'DL'"),
            "IATA_CODE_Reporting_Airline": _OTHER.format("'AA'", "'DL'"),
            "DOT_ID_Reporting_Airline": _OTHER.format("'19805'", "'19790'"),
        },
    ),
)


@dataclass(frozen=True)
class DefectResult:
    name: str
    story: str
    expected: str
    severity: str  # "error", "warn" or "none": what the contract does about the expected rule
    damaged: int
    caught: int  # quarantined or carrying any warning
    by_rule: int  # carrying the expected reason
    quarantined: int

    @property
    def share(self) -> float:
        return self.caught / self.damaged if self.damaged else 0.0


@dataclass(frozen=True)
class DefectReport:
    month: str
    sample_rows: int
    rows_per_defect: int
    month_rows: int
    month_quarantined: int
    month_warnings: dict[str, int]
    max_quarantine_fraction: float
    results: tuple[DefectResult, ...]

    def missed(self) -> tuple[DefectResult, ...]:
        """Defects a rule was meant to catch and did not catch every time."""
        return tuple(r for r in self.results if r.severity != "none" and r.caught < r.damaged)


def severity_of(contract: Contract, reason: str) -> str:
    """What the contract does about ``reason``: refuse the row, count it, or nothing."""
    if reason.startswith(("cast:", "required:")):
        return "error"
    kind, _, name = reason.partition(":")
    rules = {
        "rule": (*contract.row_rules, *contract.reference_rules),
        "unique": contract.unique_rules,
    }.get(kind, ())
    for rule in rules:
        if rule.name == name:
            return rule.severity.value
    return "none"


def _variant(con: duckdb.DuckDBPyConnection, defect: Defect, rows: int, seed: int) -> list[int]:
    """Create the table ``raw`` with ``defect`` applied. Returns the ``rowid`` of damaged rows."""
    (size,) = con.execute("SELECT count(*) FROM base").fetchone()
    chosen = [
        row[0]
        for row in con.execute(
            f"SELECT _id FROM base WHERE {defect.where} "
            f"ORDER BY hash(_id, {int(seed)}) LIMIT {rows}"
        ).fetchall()
    ]
    if not chosen:
        raise DataError(f"defect {defect.name}: no row of the month can be damaged this way")
    ids = ", ".join(str(i) for i in chosen)
    if defect.copies:
        replace = ", ".join(
            f"({expr}) AS {quote_ident(column)}" for column, expr in defect.changes.items()
        )
        star = f"* EXCLUDE (_id){f' REPLACE ({replace})' if replace else ''}"
        con.execute("CREATE OR REPLACE TABLE raw AS SELECT * EXCLUDE (_id) FROM base ORDER BY _id")
        con.execute(f"INSERT INTO raw SELECT {star} FROM base WHERE _id IN ({ids}) ORDER BY _id")
        return list(range(size, size + len(chosen)))
    replace = ", ".join(
        f"CASE WHEN _id IN ({ids}) THEN ({expr}) ELSE {quote_ident(column)} END "
        f"AS {quote_ident(column)}"
        for column, expr in defect.changes.items()
    )
    star = f"* EXCLUDE (_id){f' REPLACE ({replace})' if replace else ''}"
    con.execute(f"CREATE OR REPLACE TABLE raw AS SELECT {star} FROM base ORDER BY _id")
    return chosen


def measure(
    con: duckdb.DuckDBPyConnection,
    contract: Contract,
    constants: Mapping[str, int],
    references: Mapping[str, str],
    *,
    rows_per_defect: int,
    seed: int,
    defects: tuple[Defect, ...] = DEFECTS,
) -> tuple[DefectResult, ...]:
    """Damage rows of the table ``base`` (with ``_id`` 0, 1, ...) one defect at a time."""
    con.execute("CREATE OR REPLACE TABLE raw AS SELECT * EXCLUDE (_id) FROM base ORDER BY _id")
    untouched = apply_contract(con, contract, "raw", constants, references)
    results = []
    for defect in defects:
        damaged = _variant(con, defect, rows_per_defect, seed)
        outcome = apply_contract(con, contract, "raw", constants, references)
        ids = ", ".join(str(i) for i in damaged)
        rows = con.execute(
            f"SELECT _errors, _warnings FROM staged WHERE _row IN ({ids})"
        ).fetchall()
        reasons = [set(filter(None, f"{e};{w}".split(";"))) for e, w in rows]
        caught = sum(1 for found in reasons if found)
        by_rule = sum(1 for found in reasons if defect.expected in found)
        if defect.expected.startswith("unique:") and not by_rule:
            # A uniqueness warning is a count over the file, not a flag on a row. Both rows of a
            # repeated key are counted, so half the new count is the number of repeats noticed.
            more = outcome.warnings.get(defect.expected, 0) - untouched.warnings.get(
                defect.expected, 0
            )
            by_rule = caught = min(len(damaged), max(more, 0) // 2)
        results.append(
            DefectResult(
                defect.name,
                defect.story,
                defect.expected,
                severity_of(contract, defect.expected),
                len(damaged),
                caught,
                by_rule,
                sum(1 for errors, _ in rows if errors),
            )
        )
        log.info("defect_measured", extra={"defect": defect.name, "caught": caught})
    return tuple(results)


def render(report: DefectReport) -> str:
    lines = [
        "# What the data contracts catch",
        "",
        f"One real month ({report.month}) of {report.month_rows:,} flights. Of the rows the "
        f"contract did not flag, {report.sample_rows:,} were copied once per defect, and "
        f"{report.rows_per_defect} rows of the copy were damaged in the way described. A row is "
        "caught when it is quarantined or carries a warning; 'by its rule' counts only the rule "
        "that should notice. A defect with no rule is one that no row-level check can see.",
        "",
        "| Defect | What went wrong | Rule that should notice | Does | Damaged | Caught "
        "| By its rule | Quarantined |",
        "|" + " --- |" * 8,
    ]
    for r in report.results:
        by_rule = r.by_rule / r.damaged if r.damaged else 0.0
        lines.append(
            f"| {r.name} | {r.story} | {r.expected or 'none'} | {r.severity} | {r.damaged} "
            f"| {r.share:.0%} | {by_rule:.0%} | {r.quarantined} |"
        )
    refused = [r for r in report.results if r.severity == "error"]
    counted = [r for r in report.results if r.severity == "warn"]
    blind = [r for r in report.results if r.severity == "none"]
    every = [r for r in report.results if r.caught == r.damaged]
    lines += [
        "",
        f"- Defects a rule should refuse: {len(refused)}; caught every time: "
        f"{sum(r in every for r in refused)}.",
        f"- Defects a rule should count: {len(counted)}; caught every time: "
        f"{sum(r in every for r in counted)}.",
        f"- Defects no rule can see: {len(blind)}; rows flagged: {sum(r.caught for r in blind)} of "
        f"{sum(r.damaged for r in blind)}.",
    ]
    if report.missed():
        lines += ["", "Missed although a rule was meant to catch them:", ""]
        lines += [f"- {r.name}: {r.caught} of {r.damaged} ({r.expected})" for r in report.missed()]
    lines += [
        "",
        "## The untouched month",
        "",
        f"{report.month_quarantined} of {report.month_rows:,} rows were quarantined; a file stops "
        f"the load when more than {report.max_quarantine_fraction:.2%} of its rows are. "
        "Warnings on the real month:",
        "",
    ]
    lines += [f"- {name}: {count:,}" for name, count in sorted(report.month_warnings.items())]
    return "\n".join(lines) + "\n"


def run_defects(config: RunConfig) -> tuple[DefectReport, Path]:
    settings = config.defects
    months = config.source.months()
    year, month = (
        tuple(int(part) for part in settings.month.split("-")) if settings.month else max(months)
    )
    if (year, month) not in months:
        raise DataError(f"{year}-{month:02d} is not one of the months this config loads")
    verify_raw(config)
    contract = load_contract(config.paths.contracts_dir / "flights.yaml")
    constants = {"_partition_year": year, "_partition_month": month}
    with tempfile.TemporaryDirectory(prefix="aeroverse-defects-") as work:
        csv_path = Path(work) / "month.csv"
        extract_csv(config.paths.raw_dir / f"flights_{year}_{month:02d}.zip", csv_path)
        with duckdb.connect(config={"temp_directory": str(Path(work) / "spill")}) as con:
            con.execute(
                f"CREATE TABLE raw AS SELECT * FROM read_csv({quote_literal(csv_path)}, "
                "header = true, all_varchar = true, ignore_errors = true)"
            )
            references = load_references(con, contract, config.paths.parquet_dir)
            month_result = apply_contract(con, contract, "raw", constants, references)
            con.execute(
                "CREATE TABLE base AS SELECT * EXCLUDE (_row) FROM (SELECT r.*, s._row, "
                f"row_number() OVER (ORDER BY hash(s._row, {settings.seed})) - 1 AS _id "
                "FROM raw AS r JOIN staged AS s ON s._row = r.rowid "
                f"WHERE s._errors = '' AND s._warnings = '') WHERE _id < {settings.sample_rows} "
                "ORDER BY _id"
            )
            results = measure(
                con,
                contract,
                constants,
                references,
                rows_per_defect=settings.rows_per_defect,
                seed=settings.seed,
            )
    report = DefectReport(
        month=f"{year}-{month:02d}",
        sample_rows=settings.sample_rows,
        rows_per_defect=settings.rows_per_defect,
        month_rows=month_result.rows_read,
        month_quarantined=month_result.rows_quarantined,
        month_warnings=month_result.warnings,
        max_quarantine_fraction=contract.max_quarantine_fraction,
        results=results,
    )
    directory = config.paths.results_dir / config.name
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "defects.md").write_text(render(report), encoding="utf-8")
    with (directory / "defects.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["defect", "rule", "does", "damaged", "caught", "by_rule", "quarantined"])
        for r in report.results:
            writer.writerow(
                [r.name, r.expected, r.severity, r.damaged, r.caught, r.by_rule, r.quarantined]
            )
    return report, directory / "defects.md"
