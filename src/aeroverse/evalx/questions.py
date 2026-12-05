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
    SIMPLE = "simple"
    AMBIGUITY = "ambiguity"
    TIME = "time"
    CODE_REUSE = "code_reuse"
    GEOGRAPHY = "geography"


class _Strict(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid", frozen=True)


class Question(_Strict):
    id: str = pydantic.Field(pattern=r"^[DT]\d{3}$")
    category: Category
    question: str = pydantic.Field(min_length=10)
    reference_sql: str = pydantic.Field(min_length=10)
    ordered: bool = False  # True when the order of the rows is part of the answer
    reading: str = ""  # how the question is meant, in words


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


def check_questions(config: RunConfig, path: Path) -> list[QuestionProblem]:
    """Run every reference query. A good one returns some non-NULL rows within the limits."""
    problems = []
    for question in load_questions(path):
        try:
            result = execute_query(
                config.paths.database,
                question.reference_sql,
                timeout_seconds=config.limits.query_timeout_seconds,
                row_limit=config.limits.row_limit,
            )
        except ValidationError as exc:
            problems.append(QuestionProblem(question.id, "sql_error", str(exc)))
            continue
        if not result.rows:
            problems.append(QuestionProblem(question.id, "no_rows", "returns nothing"))
        elif all(value is None for row in result.rows for value in row):
            problems.append(QuestionProblem(question.id, "all_null", "returns only NULL"))
        elif result.truncated:
            problems.append(QuestionProblem(question.id, "too_many_rows", "exceeds the row limit"))
    return problems
