"""Tiny stand-ins for the BTS files, so data tests run offline."""

import csv
import io
import zipfile
from pathlib import Path

import yaml

from aeroverse.config import RunConfig, load_config

REPO = Path(__file__).parents[1]

LOOKUP_CSV = 'Code,Description\n"20397","PSA Airlines Inc.: OH"\n"20417","Comair Inc.: OH (1)"\n'


def flight_row(year: int = 2025, month: int = 1, day: int = 5, **overrides: object) -> dict:
    """One valid, completed, on-time flight using the BTS source column names."""
    row: dict[str, object] = {
        "Year": year,
        "Month": month,
        "DayofMonth": day,
        "DayOfWeek": 7,
        "FlightDate": f"{year}-{month:02d}-{day:02d}",
        "Reporting_Airline": "OH",
        "DOT_ID_Reporting_Airline": 20397,
        "IATA_CODE_Reporting_Airline": "OH",
        "Tail_Number": "N100AA",
        "Flight_Number_Reporting_Airline": "5001",
        "OriginAirportID": 12478,
        "OriginCityMarketID": 31703,
        "Origin": "JFK",
        "OriginCityName": "New York, NY",
        "OriginState": "NY",
        "OriginStateName": "New York",
        "DestAirportID": 12892,
        "DestCityMarketID": 32575,
        "Dest": "LAX",
        "DestCityName": "Los Angeles, CA",
        "DestState": "CA",
        "DestStateName": "California",
        "CRSDepTime": "0700",
        "DepTime": "0658",
        "DepDelay": "-2.00",
        "DepDel15": "0.00",
        "TaxiOut": "15.00",
        "WheelsOff": "0713",
        "WheelsOn": "0950",
        "TaxiIn": "6.00",
        "CRSArrTime": "1000",
        "ArrTime": "0956",
        "ArrDelay": "-4.00",
        "ArrDel15": "0.00",
        "Cancelled": "0.00",
        "CancellationCode": "",
        "Diverted": "0.00",
        "CRSElapsedTime": "360.00",
        "ActualElapsedTime": "358.00",
        "AirTime": "337.00",
        "Distance": "2475.00",
        "CarrierDelay": "",
        "WeatherDelay": "",
        "NASDelay": "",
        "SecurityDelay": "",
        "LateAircraftDelay": "",
    }
    row.update(overrides)
    return row


def cancelled_row(**overrides: object) -> dict:
    blank = dict.fromkeys(
        ["DepTime", "DepDelay", "DepDel15", "ArrTime", "ArrDelay", "ArrDel15", "AirTime"], ""
    )
    blank.update(
        dict.fromkeys(["TaxiOut", "WheelsOff", "WheelsOn", "TaxiIn", "ActualElapsedTime"], "")
    )
    return flight_row(**{**blank, "Cancelled": "1.00", "CancellationCode": "B", **overrides})


def flights_zip(rows: list[dict]) -> bytes:
    """Zip a CSV shaped like the BTS file, including its trailing comma."""
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    columns = list(flight_row())
    writer.writerow([*columns, ""])
    for row in rows:
        writer.writerow([*(row[column] for column in columns), ""])
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("On_Time_sample.csv", text.getvalue())
        archive.writestr("readme.html", "<html></html>")
    return payload.getvalue()


class FakeBTS:
    """A fetcher that serves in-memory files and records what was requested."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.calls: list[str] = []

    def __call__(self, url: str, destination: Path, timeout: float) -> None:
        self.calls.append(url)
        destination.write_bytes(self.files[url])


def make_config(tmp_path: Path, months: tuple[str, str] = ("2025-01", "2025-02")) -> RunConfig:
    """The smoke config, redirected into a temporary directory."""
    raw = yaml.safe_load((REPO / "configs/smoke.yaml").read_text(encoding="utf-8"))
    raw["paths"].update(
        database=str(tmp_path / "aeroverse.duckdb"),
        raw_dir=str(tmp_path / "raw"),
        parquet_dir=str(tmp_path / "parquet"),
        checksums_file=str(tmp_path / "raw_files.sha256"),
        contracts_dir=str(tmp_path / "contracts"),
        cache_dir=str(tmp_path / "cache"),
        cache_archive=str(tmp_path / "response_cache.tar.gz"),
        results_dir=str(tmp_path / "results"),
        dev_questions_file=str(tmp_path / "dev.yaml"),
        questions_file=str(tmp_path / "questions.yaml"),
    )
    raw["source"].update(
        flights_url="https://bts.test/{year}_{month}.zip",
        periods=[{"start": months[0], "end": months[1]}],
        lookups={"airlines": "https://bts.test/airlines.csv"},
        max_retries=2,
        workers=1,
    )
    write_contracts(tmp_path / "contracts", raw["source"]["lookups"])
    path = tmp_path / "run.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return load_config(path)


def write_contracts(directory: Path, lookups: dict[str, str]) -> None:
    """The real contracts, with the row minimum lowered to suit tiny fixtures.

    Reference rules are kept only for the lookups the fixture run actually has.
    """
    directory.mkdir(parents=True, exist_ok=True)
    for name in ("flights.yaml", "lookup.yaml"):
        contract = yaml.safe_load((REPO / "contracts" / name).read_text(encoding="utf-8"))
        contract["min_rows"] = 1
        if "reference_rules" in contract:
            contract["reference_rules"] = [
                r for r in contract["reference_rules"] if r["lookup"] in lookups
            ]
        (directory / name).write_text(yaml.safe_dump(contract), encoding="utf-8")


AIRPORTS_CSV = (
    'Code,Description\n"12478","New York, NY: John F. Kennedy International"\n'
    '"12892","Los Angeles, CA: Los Angeles International"\n'
)
MARKETS_CSV = (
    'Code,Description\n"31703","New York City, NY (Metropolitan Area)"\n'
    '"32575","Los Angeles, CA (Metropolitan Area)"\n'
)


def warehouse_files(january: list[dict], february: list[dict]) -> dict[str, bytes]:
    """Two months plus the three lookups the marts need."""
    return {
        "https://bts.test/2025_1.zip": flights_zip(january),
        "https://bts.test/2025_2.zip": flights_zip(february),
        "https://bts.test/airlines.csv": LOOKUP_CSV.encode(),
        "https://bts.test/airports.csv": AIRPORTS_CSV.encode(),
        "https://bts.test/city_markets.csv": MARKETS_CSV.encode(),
    }


def warehouse_config(directory: Path) -> RunConfig:
    make_config(directory)
    raw = yaml.safe_load((directory / "run.yaml").read_text(encoding="utf-8"))
    raw["paths"]["database"] = str(directory / "aeroverse.duckdb")
    raw["source"]["lookups"] = {
        name: f"https://bts.test/{name}.csv" for name in ("airlines", "airports", "city_markets")
    }
    (directory / "run.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    write_contracts(directory / "contracts", raw["source"]["lookups"])
    return load_config(directory / "run.yaml")


def default_files() -> dict[str, bytes]:
    return {
        "https://bts.test/2025_1.zip": flights_zip([flight_row(month=1)]),
        "https://bts.test/2025_2.zip": flights_zip([flight_row(month=2)]),
        "https://bts.test/airlines.csv": LOOKUP_CSV.encode(),
    }
