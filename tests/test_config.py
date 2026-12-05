from pathlib import Path

import pytest
import yaml

from aeroverse.config import Setup, load_config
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
