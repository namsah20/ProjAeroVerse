"""Reconcile the loaded flights with the aggregated BTS delay-cause table published on Kaggle.

The aggregate has one row per year, month, carrier and arrival airport. It is an independent
publication of the same reporting, so close agreement is evidence that nothing was lost or
double counted on the way in. It is read only; nothing here changes the dataset.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from aeroverse.config import RunConfig
from aeroverse.errors import DataError
from aeroverse.ingest.contracts import quote_literal

SOURCE_PAGE = (
    "https://www.kaggle.com/datasets/daryaheyko/airline-on-time-statistics-and-delay-causes-bts"
)
KEY = ("year", "month", "carrier", "airport")
# Measure in the aggregate, and the same quantity computed from the flights (by arrival airport).
MEASURES = {
    "arr_flights": "count(*)",
    "arr_cancelled": "count(*) FILTER (WHERE cancelled)",
    "arr_diverted": "count(*) FILTER (WHERE diverted)",
    "arr_del15": "count(*) FILTER (WHERE arr_del15)",
    "arr_delay": "coalesce(sum(arr_delay) FILTER (WHERE arr_del15), 0)",
}
LABELS = {
    "arr_flights": "Flights",
    "arr_cancelled": "Cancelled",
    "arr_diverted": "Diverted",
    "arr_del15": "Late arrivals",
    "arr_delay": "Late-arrival minutes",
}


@dataclass(frozen=True)
class YearResult:
    year: int
    months: int
    cells: int
    exact: dict[str, float]  # share of cells where the measure is equal
    totals: dict[str, tuple[float, float]]  # (flights, aggregate) over compared cells
    only_aggregate: dict[str, int]  # carrier code -> flights, absent from the flight files
    only_flights: dict[str, int]  # carrier code -> flights, absent from the aggregate


@dataclass(frozen=True)
class CrosscheckReport:
    source: Path
    years: tuple[YearResult, ...]
    months_without_reference: int
    empty_reference_rows: int

    def match_rate(self, measure: str) -> float:
        cells = sum(year.cells for year in self.years)
        return sum(year.exact[measure] * year.cells for year in self.years) / cells


def _load_reference(con: duckdb.DuckDBPyConnection, path: Path) -> None:
    if not path.is_file():
        raise DataError(
            f"cross-check file {path} is missing. Download Airline_Delay_Cause.csv from "
            f"{SOURCE_PAGE} and put it there (data/ is never committed)."
        )
    reader = "read_parquet" if path.suffix == ".parquet" else "read_csv"
    options = "" if path.suffix == ".parquet" else ", header=true, all_varchar=true"
    source = f"{reader}({quote_literal(path.as_posix())}{options})"
    columns = ", ".join(
        [
            "try_cast(year AS INTEGER) AS year",
            "try_cast(month AS INTEGER) AS month",
            "trim(carrier) AS carrier",
            "trim(airport) AS airport",
            *[f"try_cast({name} AS DOUBLE) AS {name}" for name in MEASURES],
        ]
    )
    try:
        con.execute(f"CREATE TEMP TABLE reference AS SELECT {columns} FROM {source}")
    except duckdb.Error as exc:
        raise DataError(f"cannot read cross-check file {path}: {exc}") from exc


def _load_flights(con: duckdb.DuckDBPyConnection, parquet_dir: Path) -> None:
    root = parquet_dir / "flights"
    if not any(root.glob("*/*/data.parquet")):
        raise DataError(f"no flights under {root}; run ingest first")
    pattern = quote_literal((root / "*" / "*" / "data.parquet").as_posix())
    selected = ", ".join(f"CAST({sql} AS DOUBLE) AS {name}" for name, sql in MEASURES.items())
    con.execute(
        f"CREATE TEMP TABLE flown AS SELECT CAST(year AS INTEGER) AS year, "
        f"CAST(month AS INTEGER) AS month, carrier_code AS carrier, dest_code AS airport, "
        f"{selected} FROM read_parquet({pattern}, hive_partitioning=true) GROUP BY ALL"
    )


def _carriers_missing_from(
    con: duckdb.DuckDBPyConnection, present: str, absent: str, year: int
) -> dict[str, int]:
    rows = con.execute(
        f"SELECT carrier, CAST(sum(arr_flights) AS BIGINT) FROM {present} AS p "
        f"SEMI JOIN shared_months USING (year, month) "
        f"ANTI JOIN (SELECT DISTINCT year, month, carrier FROM {absent}) USING "
        f"(year, month, carrier) WHERE year = ? GROUP BY carrier ORDER BY carrier",
        [year],
    ).fetchall()
    return dict(rows)


def reconcile(parquet_dir: Path, source: Path) -> CrosscheckReport:
    """Compare cell by cell, for carrier-months that both publications cover."""
    con = duckdb.connect()
    try:
        _load_reference(con, source)
        _load_flights(con, parquet_dir)
        (empty,) = con.execute(
            "SELECT count(*) FROM reference SEMI JOIN (SELECT DISTINCT year, month FROM flown) "
            "USING (year, month) WHERE arr_flights IS NULL"
        ).fetchone()
        con.execute("DELETE FROM reference WHERE arr_flights IS NULL")
        con.execute(
            "CREATE TEMP TABLE shared_months AS SELECT DISTINCT year, month FROM flown "
            "INTERSECT SELECT DISTINCT year, month FROM reference"
        )
        (uncovered,) = con.execute(
            "SELECT count(*) FROM (SELECT DISTINCT year, month FROM flown "
            "EXCEPT SELECT year, month FROM shared_months)"
        ).fetchone()
        con.execute(
            "CREATE TEMP TABLE shared AS SELECT DISTINCT year, month, carrier FROM flown "
            "INTERSECT SELECT DISTINCT year, month, carrier FROM reference"
        )
        sides = ", ".join(f"f.{m} AS ours_{m}, r.{m} AS theirs_{m}" for m in MEASURES)
        on = " AND ".join(f"f.{k} = r.{k}" for k in KEY)
        keys = ", ".join(f"coalesce(f.{k}, r.{k}) AS {k}" for k in KEY)
        con.execute(
            f"CREATE TEMP TABLE cells AS SELECT * FROM (SELECT {keys}, {sides} FROM flown AS f "
            f"FULL JOIN reference AS r ON {on}) SEMI JOIN shared USING (year, month, carrier)"
        )
        measures = ", ".join(
            f"avg(CAST(ours_{m} IS NOT DISTINCT FROM theirs_{m} AS INTEGER)), "
            f"coalesce(sum(ours_{m}), 0), coalesce(sum(theirs_{m}), 0)"
            for m in MEASURES
        )
        rows = con.execute(
            f"SELECT year, count(DISTINCT month), count(*), {measures} FROM cells "
            f"GROUP BY year ORDER BY year"
        ).fetchall()
        if not rows:
            raise DataError(f"{source} and the loaded flights have no carrier-month in common")
        years = []
        for year, months, cells, *values in rows:
            triples = [values[i : i + 3] for i in range(0, len(values), 3)]
            years.append(
                YearResult(
                    year=year,
                    months=months,
                    cells=cells,
                    exact={m: t[0] for m, t in zip(MEASURES, triples, strict=True)},
                    totals={m: (t[1], t[2]) for m, t in zip(MEASURES, triples, strict=True)},
                    only_aggregate=_carriers_missing_from(con, "reference", "flown", year),
                    only_flights=_carriers_missing_from(con, "flown", "reference", year),
                )
            )
    finally:
        con.close()
    return CrosscheckReport(source, tuple(years), uncovered, empty)


def _carriers(found: dict[str, int]) -> str:
    return ", ".join(f"{code} ({flights:,})" for code, flights in found.items()) or "none"


def render(report: CrosscheckReport) -> str:
    lines = [
        "# Cross-check against the BTS delay-cause aggregates",
        "",
        f"Source: [{report.source.name}]({SOURCE_PAGE}). A cell is one year, month, carrier and "
        "arrival airport. Only carrier-months present in both publications are compared.",
        "",
        "## Share of cells that agree exactly",
        "",
        "| Year | Months | Cells | " + " | ".join(LABELS.values()) + " |",
        "|" + " --- |" * (3 + len(MEASURES)),
    ]
    for year in report.years:
        shares = " | ".join(f"{year.exact[m]:.2%}" for m in MEASURES)
        lines.append(f"| {year.year} | {year.months} | {year.cells:,} | {shares} |")
    overall = " | ".join(f"{report.match_rate(m):.2%}" for m in MEASURES)
    cells = sum(year.cells for year in report.years)
    lines += [f"| All |  | {cells:,} | {overall} |", "", "## Totals over the compared cells", ""]
    lines += ["| Year | Measure | Flight files | Aggregate | Difference |", "|" + " --- |" * 5]
    for year in report.years:
        for measure, (ours, theirs) in year.totals.items():
            lines.append(
                f"| {year.year} | {LABELS[measure]} | {ours:,.0f} | {theirs:,.0f} "
                f"| {ours - theirs:+,.0f} |"
            )
    lines += ["", "## Coverage gaps", ""]
    lines += [
        "| Year | Carriers only in the aggregate (flights) | Carriers only in the flight files |",
        "|" + " --- |" * 3,
    ]
    for year in report.years:
        lines.append(
            f"| {year.year} | {_carriers(year.only_aggregate)} | {_carriers(year.only_flights)} |"
        )
    lines += [
        "",
        f"Loaded months the aggregate does not cover: {report.months_without_reference}. "
        f"Aggregate rows without any measure, ignored: {report.empty_reference_rows}.",
        "",
    ]
    return "\n".join(lines)


def as_data(report: CrosscheckReport) -> dict[str, Any]:
    """The shares that agree, by year and over all, for the data-quality page."""
    return {
        "source": SOURCE_PAGE,
        "measures": list(LABELS.values()),
        "years": [
            {
                "year": year.year,
                "months": year.months,
                "cells": year.cells,
                "exact": [year.exact[m] for m in MEASURES],
            }
            for year in report.years
        ],
        "cells": sum(year.cells for year in report.years),
        "exact": [report.match_rate(m) for m in MEASURES],
    }


def run_crosscheck(config: RunConfig) -> tuple[CrosscheckReport, Path]:
    """Write the report, and the same shares as JSON beside it for the web pages."""
    report = reconcile(config.paths.parquet_dir, config.paths.crosscheck_file)
    target = config.paths.results_dir / config.name / "crosscheck.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render(report), encoding="utf-8")
    data = json.dumps(as_data(report), indent=1)
    target.with_suffix(".json").write_text(data + "\n", encoding="utf-8")
    return report, target
