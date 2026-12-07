"""Edge cases: periods the data holds only in part, and years it skips."""

from pathlib import Path

import pytest
import yaml

from aeroverse.config import load_config
from aeroverse.ingest.contracts import load_contract
from aeroverse.pipeline.columns import is_percent, skips_years
from aeroverse.pipeline.coverage import coverage_notes
from aeroverse.web.charts import chart_for

LOADED = [(year, month) for year in (2008, 2024, 2025) for month in range(1, 13)]


def notes(question: str) -> str:
    return " ".join(coverage_notes(question, LOADED))


@pytest.mark.parametrize(
    "question",
    [
        "How many flights were scheduled in 2025?",
        "What was the cancellation rate in winter 2025?",
        "Compare 2024 and 2025 by airline.",
        "How many airlines flew more than 2000 flights in 2025?",
        "How many flights were delayed at least 2000 minutes in 2008?",
        "Which airline is the largest?",
    ],
)
def test_questions_the_data_covers_get_no_note(question: str) -> None:
    assert notes(question) == ""


def test_a_partly_loaded_winter_is_pointed_out() -> None:
    found = notes("How many flights were cancelled in winter 2024?")
    assert "December 2023 is not in the data" in found
    assert "only January 2024 and February 2024" in found
    assert "December 2007" in notes("Delays during the winter of 2008?")


def test_a_winter_with_no_year_names_every_partial_one() -> None:
    found = coverage_notes("Which airport is worst in winter?", LOADED)
    assert [note.split()[1] for note in found] == ["2008", "2009", "2024", "2026"]


def test_years_that_are_not_loaded() -> None:
    assert "no flights for 2019" in notes("How many flights were there in 2019?")
    assert "no flights for 2019 and 2020" in notes("Compare 2019 with 2020.")
    assert notes("Cancellations in winter 2020?") == "Winter 2020 is not in the data."
    assert "other years in that range" in notes("Flights per year from 2008 to 2025?")
    assert "other years in that range" in notes("How has traffic changed since 2008?")
    assert "range" not in notes("Flights per year between 2024 and 2025?")
    assert coverage_notes("Flights in 2019?", []) == ()


def test_the_published_config_loads_three_years() -> None:
    months = load_config(Path("configs/final.yaml")).source.months()
    assert coverage_notes("Flights in winter 2025?", months) == ()
    assert coverage_notes("Flights in winter 2024?", months)


def test_the_extended_config_adds_2019_to_2023_and_touches_nothing_published() -> None:
    published = load_config(Path("configs/final.yaml"))
    extended = load_config(Path("configs/extended.yaml"))
    months = extended.source.months()
    assert set(published.source.months()) < set(months)
    added = {(year, month) for year in range(2019, 2024) for month in range(1, 13)}
    assert set(months) - set(published.source.months()) == added
    assert coverage_notes("Flights in winter 2024?", months) == ()
    assert coverage_notes("Flights in winter 2020?", months) == ()
    assert coverage_notes("Flights in winter 2019?", months)  # December 2018 is not loaded
    # What the published run reads and writes stays where it was.
    for name in ("parquet_dir", "database"):
        assert getattr(extended.paths, name) != getattr(published.paths, name)
    assert extended.web and published.web
    assert extended.web.history_file != published.web.history_file
    for name in ("questions_file", "dev_questions_file", "cache_dir", "cache_archive"):
        assert getattr(extended.paths, name) == getattr(published.paths, name)
    assert extended.llm == published.llm and extended.experiment == published.experiment
    assert extended.web.results_run == published.name


def test_the_extended_contracts_differ_only_in_the_monthly_minimum() -> None:
    published = load_config(Path("configs/final.yaml")).paths.contracts_dir
    extended = load_config(Path("configs/extended.yaml")).paths.contracts_dir
    assert published != extended  # the published data's fingerprint covers its own contracts
    names = sorted(p.name for p in published.glob("*.yaml"))
    assert names == sorted(p.name for p in extended.glob("*.yaml"))
    for name in names:
        ours, theirs = load_contract(published / name), load_contract(extended / name)
        if name == "flights.yaml":
            assert theirs.min_rows < ours.min_rows  # pandemic months hold fewer flights
            theirs = theirs.model_copy(update={"min_rows": ours.min_rows})
        assert theirs == ours


def test_the_extended_layer_differs_only_in_the_years_it_names() -> None:
    published = load_config(Path("configs/final.yaml")).paths.curated_layer_dir
    extended = load_config(Path("configs/extended.yaml")).paths.curated_layer_dir
    assert published != extended  # the published run's prompts and cache keys stay as they were
    names = sorted(p.name for p in published.glob("*.yaml"))
    assert names == sorted(p.name for p in extended.glob("*.yaml"))
    for name in names:
        ours = yaml.safe_load((published / name).read_text(encoding="utf-8"))
        theirs = yaml.safe_load((extended / name).read_text(encoding="utf-8"))
        if name == "tables.yaml":
            [calendar] = [t for t in theirs["tables"] if t["name"] == "calendar"]
            assert calendar["description"].endswith("The data covers 2008 and 2019 to 2025 only.")
            calendar["description"] = next(
                t["description"] for t in ours["tables"] if t["name"] == "calendar"
            )
        assert theirs == ours


@pytest.mark.parametrize(
    ("periods", "skipped"),
    [
        ([2024, 2025], False),
        ([2008, 2024, 2025], True),
        (["2008-12", "2024-01"], True),
        (["2024-12-31", "2025-01-01"], False),
        ([1, 2, 3], False),
    ],
)
def test_skipped_years(periods: list, skipped: bool) -> None:
    assert skips_years(periods) is skipped


def test_years_with_a_gap_are_drawn_as_bars_not_a_line() -> None:
    gap = chart_for(("year", "flights"), [[2008, 3], [2024, 4], [2025, 5]], 25)
    joined = chart_for(("year", "flights"), [[2023, 3], [2024, 4], [2025, 5]], 25)
    assert (gap["kind"], joined["kind"]) == ("bar", "line")


@pytest.mark.parametrize(
    ("column", "percent"),
    [
        ("on_time_rate", True),
        ("cancellation_rate_pct", True),
        ("share_of_flights", True),
        ("Percent Delayed", True),
        ("operated_flights", False),  # holds "rate" inside a word
        ("separated", False),
        ("flights", False),
    ],
)
def test_a_percentage_is_named_by_a_whole_word(column: str, percent: bool) -> None:
    assert is_percent(column) is percent
