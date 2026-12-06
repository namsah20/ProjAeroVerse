"""Answer one typed question for a manual check, and show what happened."""

from collections.abc import Iterable

from aeroverse.config import AnsweringConfig, RunConfig, Setup
from aeroverse.llm.client import LLMClient
from aeroverse.pipeline.answer import Result, Status, answer
from aeroverse.pipeline.coverage import coverage_notes

MAX_CELL = 40


def ask(
    config: RunConfig,
    client: LLMClient,
    question: str,
    setup: Setup,
    *,
    model: str | None = None,
    refusal: bool = False,
    check_columns: bool = False,
) -> Result:
    """``refusal`` and ``check_columns`` switch on what the config leaves off."""
    answering = AnsweringConfig(
        refusal=refusal or config.answering.refusal,
        check_columns=check_columns or config.answering.check_columns,
    )
    config = config.model_copy(update={"answering": answering})
    return answer(question, setup, model or config.llm.models[0], config=config, client=client)


def _cell(value: object) -> str:
    text = "NULL" if value is None else str(value)
    return text if len(text) <= MAX_CELL else f"{text[: MAX_CELL - 3]}..."


def render(result: Result, rows: int = 20, months: Iterable[tuple[int, int]] = ()) -> str:
    """``months`` are the loaded months; with them, what the data lacks is pointed out."""
    lines = [f"setup {result.setup.value}, {result.model}: {result.status.value}"]
    lines.append(f"question: {result.question}")
    lines += [f"note:     {note}" for note in coverage_notes(result.question, months)]
    if result.reading:
        lines.append(f"reading:  {result.reading}")
    if result.status is Status.REFUSED:
        lines.append(f"refused:  {result.refusal}")
    if result.sql:
        lines += ["SQL:", *(f"  {line}" for line in result.sql.splitlines())]
    if result.error:
        lines.append(f"error:    {result.error.splitlines()[0]}")
    if result.status is Status.OK:
        more = "+" if result.truncated else ""
        lines.append(f"result ({len(result.rows)}{more} rows):")
        lines.append("  " + " | ".join(result.columns))
        lines += ["  " + " | ".join(map(_cell, row)) for row in result.rows[:rows]]
        if len(result.rows) > rows:
            lines.append(f"  ... {len(result.rows) - rows} more rows")
    used = ", ".join(result.used_ids) or "none"
    lines.append(f"context:  about {result.context_tokens} tokens; layer entries: {used}")
    origin = "from the cache" if result.cached else "new call"
    lines.append(
        f"tokens:   {result.input_tokens} in, {result.output_tokens} out "
        f"({result.thought_tokens} thinking), ${result.cost_usd:.5f}, {origin}"
    )
    lines.append(
        f"time:     context {result.context_seconds:.3f} s, model {result.model_seconds:.2f} s, "
        f"check and run {result.check_seconds:.3f} s, total {result.total_seconds:.2f} s, "
        f"attempts {result.attempts}"
    )
    return "\n".join(lines)
