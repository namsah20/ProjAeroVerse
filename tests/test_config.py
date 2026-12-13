from pathlib import Path

import pytest
import yaml

from aeroverse.config import Period, Setup, load_config
from aeroverse.errors import ValidationError

CONFIGS = Path(__file__).parents[1] / "configs"


def _base() -> dict:
    return yaml.safe_load((CONFIGS / "final.yaml").read_text(encoding="utf-8"))


def _write(tmp_path: Path, content: object) -> Path:
    path = tmp_path / "run.yaml"
    path.write_text(content if isinstance(content, str) else yaml.safe_dump(content))
    return path


def test_final_config_covers_the_full_grid() -> None:
    config = load_config(CONFIGS / "final.yaml")
    assert config.llm.models == ("gemini-3.8-flash", "gemini-3.5-flash-lite")
    assert config.experiment.setups == tuple(Setup)
    assert config.experiment.repeats == 3
    assert config.experiment.question_limit is None
    assert config.llm.temperature == 0.0
    assert config.paths.questions_file == Path("questions/test.yaml")


def test_smoke_config_is_small_and_uses_dev_questions_only() -> None:
    config = load_config(CONFIGS / "smoke.yaml")
    assert config.paths.questions_file == Path("questions/dev.yaml")
    assert config.experiment.question_limit == 2
    assert config.experiment.repeats == 1


def test_final_config_loads_the_agreed_months() -> None:
    months = load_config(CONFIGS / "final.yaml").source.months()
    assert len(months) == 36
    assert (months[0], months[11], months[12], months[-1]) == (
        (2008, 1),
        (2008, 12),
        (2024, 1),
        (2025, 12),
    )


def test_smoke_config_does_not_overwrite_the_full_build() -> None:
    final = load_config(CONFIGS / "final.yaml").paths
    smoke = load_config(CONFIGS / "smoke.yaml").paths
    assert smoke.parquet_dir != final.parquet_dir
    assert smoke.database != final.database
    assert smoke.raw_dir == final.raw_dir


def test_period_spanning_a_year_boundary() -> None:
    assert Period(start="2024-12", end="2025-02").months() == [(2024, 12), (2025, 1), (2025, 2)]


def test_config_is_immutable(tmp_path: Path) -> None:
    config = load_config(_write(tmp_path, _base()))
    with pytest.raises(Exception, match="frozen"):
        config.name = "changed"


@pytest.mark.parametrize(
    ("section", "key", "value", "location"),
    [
        ("limits", "row_limit", 0, "limits.row_limit"),
        ("limits", "typo_field", 1, "limits.typo_field"),
        ("experiment", "setups", ["A", "Z"], "experiment.setups.1"),
        ("experiment", "setups", ["A", "A"], "experiment.setups"),
        ("llm", "models", [], "llm.models"),
        ("llm", "models", ["m", "m"], "llm.models"),
        ("source", "periods", [{"start": "2025-02", "end": "2025-01"}], "source.periods.0"),
        ("source", "periods", [{"start": "2025-13", "end": "2025-13"}], "source.periods.0.start"),
        ("source", "flights_url", "https://example.test/file.zip", "source.flights_url"),
    ],
)
def test_invalid_values_name_file_and_field(
    tmp_path: Path, section: str, key: str, value: object, location: str
) -> None:
    raw = _base()
    raw[section][key] = value
    path = _write(tmp_path, raw)
    with pytest.raises(ValidationError) as info:
        load_config(path)
    assert str(path) in str(info.value)
    assert location in str(info.value)


@pytest.mark.parametrize(
    ("content", "message"),
    [("name: [unclosed", "not valid YAML"), ("- a\n- b\n", "mapping"), ("", "mapping")],
)
def test_unusable_files_are_rejected(tmp_path: Path, content: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        load_config(_write(tmp_path, content))


def test_missing_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="cannot read"):
        load_config(tmp_path / "absent.yaml")


def test_online_config_calls_one_model_under_its_own_cap() -> None:
    config = load_config(CONFIGS / "public.yaml")
    final = load_config(CONFIGS / "final.yaml")
    web = config.web
    assert web is not None and web.host == "0.0.0.0" and web.public_hosts == ()
    assert web.live_models == ("gemini-3.5-flash-lite",)
    chat = web.chat
    assert {chat.model, chat.helper_model, chat.writer} == set(web.live_models)
    assert config.llm.budget_usd == 5.0
    # Its own ledger, so the published run's spending does not count against the site's cap.
    assert config.paths.cache_dir != final.paths.cache_dir
    assert web.history_file != final.web.history_file
    assert web.results_run == "final"
    # Visitors are told what the demo cannot do.
    assert any("160" in point for point in web.notice)
    assert any("gemini-3.5-flash-lite" in point for point in web.notice)
    # The same data and meaning as the published run.
    assert config.paths.database == final.paths.database
    assert config.source == final.source
    assert config.paths.curated_layer_dir == final.paths.curated_layer_dir


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"live_models": ["gemini-9"]}, "web.live_models not in llm.models"),
        ({"live_models": ["gemini-3.5-flash-lite"]}, "is not one of web.live_models"),
        ({"host": "192.168.1.5"}, "web.host"),
    ],
)
def test_web_settings_that_cannot_work_fail_at_load(
    tmp_path: Path, change: dict, message: str
) -> None:
    raw = _base()
    raw["web"].update(change)
    with pytest.raises(ValidationError, match=message):
        load_config(_write(tmp_path, raw))
