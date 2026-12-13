"""Run configuration: YAML files in configs/ loaded into frozen Pydantic models.

Relative paths are relative to the repository root, where make and the CLI run.
Secrets never appear here; the API key is read only by the LLM client.
"""

from enum import StrEnum
from pathlib import Path
from typing import Literal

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


class Period(_Strict):
    """An inclusive range of months, written as YYYY-MM."""

    start: str = pydantic.Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    end: str = pydantic.Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")

    @pydantic.model_validator(mode="after")
    def _ordered(self) -> "Period":
        if self.start > self.end:
            raise ValueError("start must not be after end")
        return self

    def months(self) -> list[tuple[int, int]]:
        first, last = (int(s[:4]) * 12 + int(s[5:]) - 1 for s in (self.start, self.end))
        return [(index // 12, index % 12 + 1) for index in range(first, last + 1)]


class SourceConfig(_Strict):
    """Where the raw BTS files come from and which months to load."""

    flights_url: str
    periods: tuple[Period, ...] = pydantic.Field(min_length=1)
    lookups: dict[str, str] = pydantic.Field(default_factory=dict)
    timeout_seconds: float = pydantic.Field(gt=0)
    max_retries: int = pydantic.Field(ge=0)
    initial_backoff_seconds: float = pydantic.Field(gt=0)
    workers: int = pydantic.Field(ge=1, le=8)

    @pydantic.field_validator("flights_url")
    @classmethod
    def _has_placeholders(cls, value: str) -> str:
        if "{year}" not in value or "{month}" not in value:
            raise ValueError("must contain {year} and {month}")
        return value

    def months(self) -> list[tuple[int, int]]:
        return sorted({month for period in self.periods for month in period.months()})


class PathsConfig(_Strict):
    data_dir: Path
    raw_dir: Path
    parquet_dir: Path
    database: Path
    checksums_file: Path
    contracts_dir: Path
    curated_layer_dir: Path
    drafted_layer_dir: Path
    reviewed_layer_dir: Path
    # Where a person edits a copy of the draft, and records every change.
    review_copy_dir: Path | None = None
    review_log_file: Path | None = None
    questions_file: Path
    dev_questions_file: Path
    results_dir: Path
    cache_dir: Path
    # Where replies to questions typed by hand are stored, apart from the published cache.
    adhoc_cache_dir: Path | None = None
    # Ambiguity tags kept apart from a frozen question file.
    annotations_file: Path | None = None
    # Labels set by hand for wrong answers the rules do not explain.
    manual_labels_file: Path | None = None
    # Committed copy of the cache, unpacked before an experiment so that it can be replayed.
    cache_archive: Path | None = None
    # Kaggle's aggregated delay-cause file, fetched by hand; used only by the cross-check.
    crosscheck_file: Path = Path("data/external/Airline_Delay_Cause.csv")


class Price(_Strict):
    input_usd_per_million: float = pydantic.Field(ge=0)
    output_usd_per_million: float = pydantic.Field(ge=0)


class LLMConfig(_Strict):
    models: tuple[str, ...] = pydantic.Field(min_length=1)
    temperature: float = pydantic.Field(default=0.0, ge=0.0, le=2.0)
    max_retries: int = pydantic.Field(ge=0)
    initial_backoff_seconds: float = pydantic.Field(gt=0)
    json_repair_attempts: int = pydantic.Field(ge=0)
    thinking_level: Literal["minimal", "low", "medium", "high"]
    max_output_tokens: int = pydantic.Field(gt=0)
    request_timeout_seconds: float = pydantic.Field(gt=0)
    workers: int = pydantic.Field(ge=1, le=32)
    budget_usd: float = pydantic.Field(ge=0)  # hard cap on money spent across all runs
    pricing: dict[str, Price]

    _unique_models = pydantic.field_validator("models")(_no_duplicates)

    @pydantic.model_validator(mode="after")
    def _every_model_priced(self) -> "LLMConfig":
        missing = sorted(set(self.models) - set(self.pricing))
        if missing:
            raise ValueError(f"no pricing for model(s): {', '.join(missing)}")
        return self


class LimitsConfig(_Strict):
    query_timeout_seconds: float = pydantic.Field(gt=0)
    row_limit: int = pydantic.Field(gt=0)
    sql_retries: int = pydantic.Field(ge=0)
    memory_limit_mb: int = pydantic.Field(default=2048, gt=0)  # DuckDB memory for one query
    max_result_chars: int = pydantic.Field(default=1_000_000, gt=0)  # text in one result


class ExperimentConfig(_Strict):
    setups: tuple[Setup, ...] = pydantic.Field(min_length=1)
    repeats: int = pydantic.Field(ge=1)
    question_limit: int | None = pydantic.Field(default=None, ge=1)
    fewshot_ids: tuple[str, ...] = ()  # development questions shown to setup E
    freeze_tag: str | None = None  # git tag the question file must match

    _unique_setups = pydantic.field_validator("setups")(_no_duplicates)


class AnsweringConfig(_Strict):
    """Optional behaviour of the answering pipeline.

    Both are off for the published runs: each changes what is sent to the model.
    """

    refusal: bool = False  # ask for {sql, reading_used, refuse, reason}, so the model can refuse
    check_columns: bool = False  # reject unknown columns before the query runs


class RetrievalConfig(_Strict):
    threshold: float = pydantic.Field(ge=50, le=100)
    max_entries: int = pydantic.Field(default=25, ge=1)  # size cap of one retrieved slice


class DraftConfig(_Strict):
    """How the AI-drafted layer (setup D) is produced."""

    model: str
    thinking_level: Literal["minimal", "low", "medium", "high"]
    max_output_tokens: int = pydantic.Field(gt=0)
    repair_attempts: int = pydantic.Field(default=2, ge=0, le=5)  # per step, for invalid YAML
    sample_rows: int = pydantic.Field(default=3, ge=0, le=20)  # of every table
    top_values: int = pydantic.Field(default=5, ge=1, le=20)  # most frequent, of every column


class ReportConfig(_Strict):
    """How uncertainty is estimated. The seed makes intervals reproducible."""

    bootstrap_samples: int = pydantic.Field(default=10000, ge=100)
    confidence: float = pydantic.Field(default=0.95, gt=0.5, lt=1.0)
    seed: int = pydantic.Field(default=5130, ge=0)


class DefectsConfig(_Strict):
    """The test of the data contracts: real rows are damaged on purpose and counted."""

    month: str | None = pydantic.Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    sample_rows: int = pydantic.Field(default=20000, ge=1000)  # clean rows copied per defect
    rows_per_defect: int = pydantic.Field(default=100, ge=10)
    seed: int = pydantic.Field(default=5130, ge=0)

    @pydantic.model_validator(mode="after")
    def _fits(self) -> "DefectsConfig":
        if self.rows_per_defect > self.sample_rows:
            raise ValueError("rows_per_defect cannot exceed sample_rows")
        return self


class AblationConfig(_Strict):
    """Parts of the curated layer taken out one at a time, to see what each is worth."""

    model: str  # the one model that answers; one of ``llm.models``
    variants: tuple[str, ...] = pydantic.Field(min_length=1)  # names known to evalx.ablation
    layers_dir: Path = Path("layers/ablation")  # where the damaged copies of the layer are written
    repeats: int = pydantic.Field(default=1, ge=1)

    _unique_variants = pydantic.field_validator("variants")(_no_duplicates)


class LatencyConfig(_Strict):
    """Which development questions are timed with fresh model calls."""

    question_ids: tuple[str, ...] = pydantic.Field(min_length=1)

    _unique_ids = pydantic.field_validator("question_ids")(_no_duplicates)


class ReviewLogRef(_Strict):
    """One review log to summarise in the write-up."""

    title: str = pydantic.Field(min_length=1)
    log: Path
    categories: Path | None = None  # for a log without a category column


class WriteupConfig(_Strict):
    """Figures for the report and slides."""

    architecture_figure: Path
    dpi: int = pydantic.Field(default=300, ge=100, le=600)
    review_logs: tuple[ReviewLogRef, ...] = ()


class ChatConfig(_Strict):
    """The conversation around the answering pipeline."""

    setup: Setup = Setup.C
    model: str  # writes the SQL, unless another is chosen in the interface
    helper_model: str  # reads follow-ups, and words the answers unless ``writer_model`` is set
    writer_model: str | None = None  # words the answers; the helper when left out
    history_turns: int = pydantic.Field(default=6, ge=0, le=20)  # earlier turns it is shown
    narrate_rows: int = pydantic.Field(default=40, ge=1, le=200)
    refusal: bool = True  # let it say that the data cannot answer
    trial_file: Path = Path("questions/chat_trial.yaml")  # scripted conversations for `chat-trial`

    @property
    def writer(self) -> str:
        return self.writer_model or self.helper_model


class WebConfig(_Strict):
    """The web interface: on this machine, or online behind a proxy (see docs/deploy.md)."""

    # The loopback address keeps it on this machine. 0.0.0.0 is only for a container behind the
    # proxy, and then the names it is reached by must be given (``public_hosts`` or the
    # ``--public-host`` option); a server without them refuses to start.
    host: Literal["127.0.0.1", "localhost", "0.0.0.0"] = "127.0.0.1"
    port: int = pydantic.Field(default=8765, ge=1024, le=65535)
    public_hosts: tuple[str, ...] = ()
    # The models a visitor can have called; all of llm.models when left empty.
    live_models: tuple[str, ...] = ()
    # Shown to every visitor above the pages, one point each: what an online demo cannot do.
    notice: tuple[str, ...] = ()
    history_file: Path
    frontend_dir: Path
    suggestion_ids: tuple[str, ...] = ()  # development questions offered as examples
    max_question_chars: int = pydantic.Field(default=500, ge=50, le=4000)
    # Questions and other changes accepted in any minute, and the largest request body read.
    requests_per_minute: int = pydantic.Field(default=30, ge=1, le=600)
    max_body_bytes: int = pydantic.Field(default=32768, ge=1024, le=1_048_576)
    chart_rows: int = pydantic.Field(default=25, ge=2, le=100)  # bars drawn before clipping
    # The run whose results the evaluation pages show; the run of this config when left out.
    results_run: str | None = pydantic.Field(default=None, min_length=1)
    # More runs the evaluation pages can show, by name, with one line about each.
    other_runs: dict[str, str] = {}
    chat: ChatConfig


class RunConfig(_Strict):
    name: str = pydantic.Field(min_length=1)
    paths: PathsConfig
    source: SourceConfig
    llm: LLMConfig
    limits: LimitsConfig
    experiment: ExperimentConfig
    retrieval: RetrievalConfig
    draft: DraftConfig
    report: ReportConfig = ReportConfig()
    defects: DefectsConfig = DefectsConfig()
    ablation: AblationConfig | None = None
    answering: AnsweringConfig = AnsweringConfig()
    latency: LatencyConfig | None = None
    writeup: WriteupConfig | None = None
    web: WebConfig | None = None

    @pydantic.model_validator(mode="after")
    def _chat_models_known(self) -> "RunConfig":
        if self.web is None:
            return self
        if self.web.chat.model not in self.llm.models:
            raise ValueError(f"web.chat.model {self.web.chat.model} is not one of llm.models")
        for field, name in (
            ("helper_model", self.web.chat.helper_model),
            ("writer_model", self.web.chat.writer),
        ):
            if name not in self.llm.pricing:
                raise ValueError(f"no pricing for web.chat.{field} {name}")
        unknown = sorted(set(self.web.live_models) - set(self.llm.models))
        if unknown:
            raise ValueError(f"web.live_models not in llm.models: {', '.join(unknown)}")
        if self.web.live_models and self.web.chat.model not in self.web.live_models:
            raise ValueError(f"web.chat.model {self.web.chat.model} is not one of web.live_models")
        return self

    @pydantic.model_validator(mode="after")
    def _ablation_model_known(self) -> "RunConfig":
        if self.ablation is not None and self.ablation.model not in self.llm.models:
            raise ValueError(f"ablation.model {self.ablation.model} is not one of llm.models")
        return self

    @pydantic.model_validator(mode="after")
    def _draft_model_priced(self) -> "RunConfig":
        if self.draft.model not in self.llm.pricing:
            raise ValueError(f"no pricing for draft model {self.draft.model}")
        return self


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
