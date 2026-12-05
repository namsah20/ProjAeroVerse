"""Run configuration: YAML files in configs/ loaded into frozen Pydantic models.

Relative paths are relative to the repository root, where make and the CLI run.
Secrets never appear here; the API key is read only by the LLM client.
"""

from enum import StrEnum
from pathlib import Path

import pydantic
import yaml

from aeroverse.errors import ValidationError


class Setup(StrEnum):
    """The experiment columns. Each has its own context builder."""

    A = "A"
    B = "B"
    C = "C"
    D_RAW = "D-raw"
    D_REVIEWED = "D-reviewed"
    E = "E"
    F = "F"


class _Strict(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid", frozen=True)


def _no_duplicates(values: tuple) -> tuple:
    if len(set(values)) != len(values):
        raise ValueError("contains duplicate entries")
    return values


class PathsConfig(_Strict):
    data_dir: Path
    raw_dir: Path
    parquet_dir: Path
    database: Path
    contracts_dir: Path
    curated_layer_dir: Path
    drafted_layer_dir: Path
    reviewed_layer_dir: Path
    questions_file: Path
    results_dir: Path
    cache_dir: Path


class LLMConfig(_Strict):
    models: tuple[str, ...] = pydantic.Field(min_length=1)
    temperature: float = pydantic.Field(default=0.0, ge=0.0, le=2.0)
    max_retries: int = pydantic.Field(ge=0)
    initial_backoff_seconds: float = pydantic.Field(gt=0)
    json_repair_attempts: int = pydantic.Field(ge=0)

    _unique_models = pydantic.field_validator("models")(_no_duplicates)


class LimitsConfig(_Strict):
    query_timeout_seconds: float = pydantic.Field(gt=0)
    row_limit: int = pydantic.Field(gt=0)
    sql_retries: int = pydantic.Field(ge=0)


class ExperimentConfig(_Strict):
    setups: tuple[Setup, ...] = pydantic.Field(min_length=1)
    repeats: int = pydantic.Field(ge=1)
    question_limit: int | None = pydantic.Field(default=None, ge=1)

    _unique_setups = pydantic.field_validator("setups")(_no_duplicates)


class RunConfig(_Strict):
    name: str = pydantic.Field(min_length=1)
    paths: PathsConfig
    llm: LLMConfig
    limits: LimitsConfig
    experiment: ExperimentConfig


def load_config(path: Path | str) -> RunConfig:
    """Load one run config, raising ValidationError that names the file and fields."""
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise ValidationError(f"cannot read config {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ValidationError(f"config {path} is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValidationError(f"config {path} must contain a mapping at the top level")
    try:
        return RunConfig.model_validate(raw)
    except pydantic.ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        raise ValidationError(f"invalid config {path}: {problems}") from exc
