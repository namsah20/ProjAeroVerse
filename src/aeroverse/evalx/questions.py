"""Load question files and check that every reference SQL gives a usable answer."""

import hashlib
from collections import Counter
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import pydantic
import yaml

from aeroverse.config import RunConfig
from aeroverse.errors import ValidationError
from aeroverse.pipeline.executor import execute_query


class Category(StrEnum):
    """The type of a question. The frozen sets use five; the format allows more."""

    SIMPLE = "simple"
    RANKING = "ranking"
    TIME = "time"
    AMBIGUITY = "ambiguity"
    AMBIGUOUS_METRIC = "ambiguous_metric"
    CODE_REUSE = "code_reuse"
    GEOGRAPHY = "geography"
    UNANSWERABLE = "unanswerable"


class Ambiguity(StrEnum):
    """What a question leaves open to more than one reading."""

    NONE = "none"
    METRIC = "metric"
    TIME = "time"
    ENTITY = "entity"
    GEOGRAPHY = "geography"


class _Strict(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid", frozen=True)


class Reading(_Strict):
    """Another answer that is also right, and why."""

    sql: str = pydantic.Field(min_length=10)
    reason: str = pydantic.Field(min_length=1)


class Question(_Strict):
    id: str = pydantic.Field(pattern=r"^[DTS]\d{3}$")  # development, test or starter
    category: Category = pydantic.Field(validation_alias=pydantic.AliasChoices("category", "type"))
    question: str = pydantic.Field(
        min_length=10, validation_alias=pydantic.AliasChoices("question", "text")
    )
    ambiguity: Ambiguity | None = None
    reference_sql: str = ""  # empty only for a question that should be refused
    valid_readings: tuple[Reading, ...] = ()
    should_refuse: bool = False
    ordered: bool = False  # True when the order of the rows is part of the answer
    reading: str = ""  # how the question is meant, in words
    starter: bool = False  # a template question, not part of any experiment

    @pydantic.model_validator(mode="after")
    def _answerable_or_refused(self) -> "Question":
        if self.should_refuse:
            if self.reference_sql or self.valid_readings:
                raise ValueError("a question that should be refused has no reference SQL")
        elif len(self.reference_sql.strip()) < 10:
            raise ValueError("reference_sql is required unless should_refuse is true")
        if self.category is Category.UNANSWERABLE and not self.should_refuse:
            raise ValueError("an unanswerable question must set should_refuse")
        return self


class QuestionFile(_Strict):
    questions: tuple[Question, ...]

    @pydantic.model_validator(mode="after")
    def _unique(self) -> "QuestionFile":
        for label, values in (
            ("id", [q.id for q in self.questions]),
            ("question text", [q.question.strip().lower() for q in self.questions]),
        ):
            repeated = sorted(value for value, count in Counter(values).items() if count > 1)
            if repeated:
                raise ValueError(f"duplicate {label}: {', '.join(repeated)}")
        return self


@dataclass(frozen=True)
class QuestionProblem:
    id: str
    kind: str
    detail: str


def load_questions(path: Path) -> tuple[Question, ...]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return QuestionFile.model_validate(raw).questions
    except (OSError, yaml.YAMLError) as exc:
        raise ValidationError(f"cannot read question file {path}: {exc}") from exc
    except pydantic.ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(map(str, error['loc']))}: {error['msg']}" for error in exc.errors()[:10]
        )
        raise ValidationError(f"invalid question file {path}: {problems}") from exc


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _query_problem(config: RunConfig, sql: str) -> tuple[str, str] | None:
    try:
        result = execute_query(
            config.paths.database,
            sql,
            timeout_seconds=config.limits.query_timeout_seconds,
            row_limit=config.limits.row_limit,
        )
    except ValidationError as exc:
        return "sql_error", str(exc)
    if not result.rows:
        return "no_rows", "returns nothing"
    if all(value is None for row in result.rows for value in row):
        return "all_null", "returns only NULL"
    if result.truncated:
        return "too_many_rows", "exceeds the row limit"
    return None


def check_questions(config: RunConfig, path: Path) -> list[QuestionProblem]:
    """Run every reference query and valid reading. Each returns some rows within the limits.

    Questions that should be refused have nothing to run.
    """
    problems = []
    for question in load_questions(path):
        if question.should_refuse:
            continue
        queries = [("", question.reference_sql)]
        queries += [(f"reading {i}: ", r.sql) for i, r in enumerate(question.valid_readings, 1)]
        for label, sql in queries:
            found = _query_problem(config, sql)
            if found:
                problems.append(QuestionProblem(question.id, found[0], f"{label}{found[1]}"))
    return problems
