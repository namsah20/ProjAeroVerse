"""Command-line entry point. It only parses arguments; the logic lives in the modules."""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from aeroverse.chat.trial import chosen_scripts, run_chat_trial
from aeroverse.config import Setup, load_config
from aeroverse.errors import AeroVerseError
from aeroverse.evalx.ablation import plan_ablation, run_ablation
from aeroverse.evalx.harness import check_harness
from aeroverse.evalx.latency import run_latency
from aeroverse.evalx.questions import check_questions, file_hash, load_questions
from aeroverse.evalx.report import build_report
from aeroverse.evalx.runner import describe, plan_run, run_experiment
from aeroverse.evalx.writeup import build_writeup
from aeroverse.ingest.crosscheck import run_crosscheck
from aeroverse.ingest.defects import run_defects
from aeroverse.ingest.download import download_all
from aeroverse.ingest.load import ingest as run_ingest
from aeroverse.layer.drafter import draft_layer, plan_draft, prepare_layers
from aeroverse.layer.review import apply_review, start_review
from aeroverse.llm.archive import pack
from aeroverse.llm.client import build_client, gemini_transport, probe
from aeroverse.logging import configure_logging
from aeroverse.marts.build import build_marts
from aeroverse.pipeline.ask import ask as ask_question
from aeroverse.pipeline.ask import render
from aeroverse.secretscan import check as check_secrets
from aeroverse.web.server import serve

app = typer.Typer(help="AeroVerse pipeline and experiment commands.", no_args_is_help=True)

DEFAULT_CONFIG = Path("configs/final.yaml")

ConfigOption = Annotated[Path, typer.Option("--config", help="Run config YAML.")]
LimitOption = Annotated[
    int | None, typer.Option("--limit", min=1, help="Only the first N questions (smoke runs).")
]


@app.callback()
def _setup() -> None:
    configure_logging()


@contextmanager
def _reporting_errors() -> Iterator[None]:
    """Turn expected failures into one clear message and a non-zero exit."""
    try:
        yield
    except AeroVerseError as exc:
        typer.echo(f"error ({type(exc).__name__}): {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command()
def data(
    config: ConfigOption = DEFAULT_CONFIG,
    repin: Annotated[
        bool, typer.Option("--repin", help="Download again and accept new checksums.")
    ] = False,
) -> None:
    """Download the raw BTS files and verify checksums."""
    with _reporting_errors():
        report = download_all(load_config(config), repin=repin)
    typer.echo(
        f"data: {len(report.downloaded)} downloaded, {len(report.reused)} already verified, "
        f"{len(report.newly_pinned)} newly pinned"
    )


@app.command()
def ingest(config: ConfigOption = DEFAULT_CONFIG) -> None:
    """Load raw files to Parquet and run the data-quality contracts."""
    with _reporting_errors():
        report = run_ingest(load_config(config))
    typer.echo(
        f"ingest: {len(report.built)} built, {len(report.reused)} up to date, "
        f"{report.rows_loaded} rows loaded, {report.rows_quarantined} quarantined"
    )


@app.command()
def crosscheck(config: ConfigOption = DEFAULT_CONFIG) -> None:
    """Reconcile the loaded flights with Kaggle's aggregated delay-cause table."""
    with _reporting_errors():
        result, target = run_crosscheck(load_config(config))
    cells = sum(year.cells for year in result.years)
    typer.echo(
        f"crosscheck: {cells} cells, flights agree in {result.match_rate('arr_flights'):.2%} "
        f"-> {target}"
    )


@app.command()
def defects(config: ConfigOption = DEFAULT_CONFIG) -> None:
    """Damage real rows on purpose and count how many the data contracts catch."""
    with _reporting_errors():
        report, target = run_defects(load_config(config))
    caught = sum(r.caught == r.damaged for r in report.results if r.severity != "none")
    seen = sum(r.severity != "none" for r in report.results)
    typer.echo(
        f"defects: {len(report.results)} kinds of damage; {caught} of the {seen} that a rule "
        f"should notice are caught every time -> {target}"
    )


@app.command()
def marts(config: ConfigOption = DEFAULT_CONFIG) -> None:
    """Build the DuckDB star schema."""
    with _reporting_errors():
        report = build_marts(load_config(config))
    typer.echo(f"marts: {'rebuilt' if report.rebuilt else 'up to date'} at {report.database}")


@app.command(name="probe")
def probe_models(config: ConfigOption = DEFAULT_CONFIG) -> None:
    """Make one tiny real call to each configured model (costs a fraction of a cent)."""
    with _reporting_errors():
        run = load_config(config)
        client = build_client(run.llm, run.paths.cache_dir)
        results = probe(client)
    for model, response in results:
        typer.echo(
            f"{model}: answered by {response.model_version}, {response.input_tokens} in, "
            f"{response.output_tokens} out ({response.thought_tokens} thinking), "
            f"${response.cost_usd:.6f}{' [cached]' if response.cached else ''}"
        )
    typer.echo(f"total spent so far: ${client.spent_usd:.4f} of ${run.llm.budget_usd:.2f}")


@app.command(name="check-questions")
def check_question_file(
    config: ConfigOption = DEFAULT_CONFIG,
    file: Annotated[Path | None, typer.Option(help="Question file; default from config.")] = None,
    verbose: Annotated[
        bool, typer.Option("--verbose", help="Show error details, which may quote the SQL.")
    ] = False,
) -> None:
    """Run every reference query and report problems by question id."""
    with _reporting_errors():
        run = load_config(config)
        path = file or run.paths.questions_file
        problems = check_questions(run, path)
        questions = load_questions(path)
    counts = Counter(q.category.value for q in questions)
    typer.echo(f"{path}: {len(questions)} questions, sha256 {file_hash(path)[:12]}")
    typer.echo(", ".join(f"{name}={count}" for name, count in sorted(counts.items())))
    for problem in problems:
        detail = f": {problem.detail}" if verbose else ""
        typer.echo(f"{problem.id} {problem.kind}{detail}")
    typer.echo(f"{len(problems)} problem(s)")
    if problems:
        raise typer.Exit(code=1)


@app.command()
def layers(config: ConfigOption = DEFAULT_CONFIG) -> None:
    """Validate the semantic layers, drafting setup D's layer if it does not exist."""
    with _reporting_errors():
        counts = prepare_layers(load_config(config), gemini_transport())
    summary = ", ".join(f"{setup}={count}" for setup, count in counts.items()) or "none needed"
    typer.echo(f"layers: valid, entries per setup: {summary}")


REDRAFT_CONFIG = Path("configs/redraft.yaml")
RedraftOption = Annotated[Path, typer.Option("--config", help="Run config YAML.")]


@app.command()
def draft(
    config: RedraftOption = REDRAFT_CONFIG,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Only count the calls and estimate their cost.")
    ] = False,
) -> None:
    """Draft a new semantic layer for setup D in three steps (costs money)."""
    with _reporting_errors():
        run = load_config(config)
        if dry_run:
            typer.echo(plan_draft(run))
            return
        report = draft_layer(run, gemini_transport())
    typer.echo(
        f"draft: {report.entries} entries by {report.model}, replies per step "
        f"{', '.join(map(str, report.replies))}, ${report.cost_usd:.4f} -> {report.path}"
    )


@app.command(name="review-start")
def review_start(config: RedraftOption = REDRAFT_CONFIG) -> None:
    """Make a copy of the draft to edit by hand, and an empty review log."""
    with _reporting_errors():
        copy, record = start_review(load_config(config))
    typer.echo(f"review-start: edit the layer in {copy} and record every fix in {record}")


@app.command(name="review-apply")
def review_apply(config: RedraftOption = REDRAFT_CONFIG) -> None:
    """Write the reviewed layer from the edited copy and summarise the review log."""
    with _reporting_errors():
        report = apply_review(load_config(config))
    typer.echo(
        f"review-apply: {len(report.changed)} changed, {len(report.added)} added, "
        f"{len(report.removed)} removed; {report.fixes} fixes, {report.minutes:g} minutes"
    )
    typer.echo(f"reviewed layer -> {report.layer}; summary -> {report.summary}")


@app.command()
def ask(
    question: Annotated[str, typer.Argument(help="A question about the flight data.")],
    setup: Annotated[Setup, typer.Option(help="Which context the model is given.")] = Setup.C,
    model: Annotated[str | None, typer.Option(help="Model id; default the primary one.")] = None,
    refusal: Annotated[
        bool, typer.Option("--refusal", help="Let the model refuse unanswerable questions.")
    ] = False,
    check_columns: Annotated[
        bool, typer.Option("--check-columns", help="Reject unknown columns before running.")
    ] = False,
    rows: Annotated[int, typer.Option(min=1, help="Most result rows to print.")] = 20,
    config: ConfigOption = DEFAULT_CONFIG,
) -> None:
    """Answer one question (a manual check; costs money unless the reply is cached)."""
    with _reporting_errors():
        run = load_config(config)
        client = build_client(
            run.llm, run.paths.cache_dir, run.paths.cache_archive, run.paths.adhoc_cache_dir
        )
        result = ask_question(
            run,
            client,
            question,
            setup,
            model=model,
            refusal=refusal,
            check_columns=check_columns,
        )
    typer.echo(render(result, rows, run.source.months()))
    typer.echo(f"total spent so far: ${client.spent_usd:.4f} of ${run.llm.budget_usd:.2f}")


@app.command()
def experiment(
    config: ConfigOption = DEFAULT_CONFIG,
    limit: LimitOption = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Only count the calls and estimate their cost.")
    ] = False,
) -> None:
    """Run the experiment grid. Interrupted runs resume from the cache and the results file."""
    with _reporting_errors():
        run = load_config(config)
        client = build_client(run.llm, run.paths.cache_dir, run.paths.cache_archive)
        if dry_run:
            typer.echo(describe(plan_run(run, client, limit=limit)))
            return
        summary = run_experiment(run, client, limit=limit)
    statuses = ", ".join(f"{name}={count}" for name, count in sorted(summary.statuses.items()))
    typer.echo(
        f"experiment: {summary.records}/{summary.planned} answers ({statuses}) -> {summary.path}"
    )
    typer.echo(f"total spent so far: ${summary.spent_usd:.4f} of ${run.llm.budget_usd:.2f}")


@app.command(name="run")
def run_config(
    config: Annotated[Path, typer.Argument(help="Run config YAML.")] = DEFAULT_CONFIG,
    limit: LimitOption = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Only count the calls and estimate their cost.")
    ] = False,
) -> None:
    """The experiment step, with the config as an argument: `aeroverse run configs/final.yaml`."""
    experiment(config, limit, dry_run)


@app.command()
def ablate(
    config: ConfigOption = DEFAULT_CONFIG,
    limit: LimitOption = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Only count the calls and estimate their cost.")
    ] = False,
) -> None:
    """Answer the test questions with the curated layer minus one part at a time."""
    with _reporting_errors():
        run = load_config(config)
        client = build_client(run.llm, run.paths.cache_dir, run.paths.cache_archive)
        if dry_run:
            plans = plan_ablation(run, client, limit=limit)
            for name, plan in plans.items():
                typer.echo(
                    f"{name}: {plan.answers} answers, {plan.cached} replayed, {plan.calls} calls, "
                    f"about ${plan.estimated_usd:.2f} (ceiling ${plan.ceiling_usd:.2f})"
                )
            total = sum(p.estimated_usd for p in plans.values())
            typer.echo(
                f"in all about ${total:.2f}; ${run.llm.budget_usd - client.spent_usd:.2f} left"
            )
            return
        summaries, target = run_ablation(run, client, limit=limit)
    for name, summary in summaries.items():
        typer.echo(f"ablate {name}: {summary.records}/{summary.planned} answers -> {summary.path}")
    typer.echo(f"ablate: report -> {target}")


@app.command()
def writeup(config: ConfigOption = DEFAULT_CONFIG) -> None:
    """Make the report figures and the numbers file from a finished run. No API calls."""
    with _reporting_errors():
        summary = build_writeup(load_config(config))
    typer.echo(f"writeup: {len(summary.files)} files; numbers -> {summary.directory}/numbers.md")


@app.command()
def web(
    config: ConfigOption = DEFAULT_CONFIG,
    new_session: Annotated[
        bool,
        typer.Option("--new-session", help="Replace the session link; old links stop working."),
    ] = False,
    public_host: Annotated[
        list[str] | None,
        typer.Option(
            "--public-host",
            envvar="AEROVERSE_PUBLIC_HOST",
            help="A name the site is reached by online, behind the HTTPS proxy (docs/deploy.md).",
        ),
    ] = None,
) -> None:
    """Serve the web interface: on this machine, or online with a public host. New questions cost
    money."""
    with _reporting_errors():
        serve(
            load_config(config),
            announce=typer.echo,
            new_session=new_session,
            public_hosts=public_host or (),
        )


@app.command(name="chat-trial")
def chat_trial(
    config: ConfigOption = DEFAULT_CONFIG,
    label: Annotated[str, typer.Option("--label", help="Names the files of this trial.")] = "trial",
    limit: LimitOption = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Only count the conversations and messages.")
    ] = False,
) -> None:
    """Run scripted conversations through the chat and count its habits. New replies cost money."""
    with _reporting_errors():
        run = load_config(config)
        if dry_run:
            scripts = chosen_scripts(run, limit)
            messages = sum(len(s.messages) for s in scripts)
            typer.echo(f"dry run: {len(scripts)} conversations, {messages} messages")
            return
        trial, habits, target = run_chat_trial(run, label=label, limit=limit)
    typer.echo(
        f"chat-trial: {habits.turns} messages, {habits.errors} errors, spent "
        f"${trial.spent_usd:.4f} now -> {target}"
    )


@app.command()
def secrets(
    files: Annotated[list[Path] | None, typer.Argument(help="Default: every tracked file.")] = None,
    history: Annotated[
        bool, typer.Option("--history", help="Look through every commit as well.")
    ] = False,
) -> None:
    """Fail if a file, or the Git history, holds something that looks like an API key."""
    with _reporting_errors():
        count = check_secrets(Path.cwd(), files or (), history=history)
    where = " or the history" if history else ""
    typer.echo(f"secrets: none found in {count} files{where}")


@app.command(name="harness-check")
def harness_check(
    config: ConfigOption = Path("configs/starter.yaml"), limit: LimitOption = None
) -> None:
    """Run, resume and report the harness with a scripted model. No API calls."""
    with _reporting_errors():
        summary = check_harness(load_config(config), limit=limit)
    statuses = ", ".join(f"{name}={count}" for name, count in sorted(summary.statuses.items()))
    typer.echo(f"harness-check: {summary.records}/{summary.planned} answers ({statuses})")
    typer.echo(
        f"{summary.matches} correct; {summary.calls} scripted calls, "
        f"{summary.calls_on_rerun} on the rerun; report -> {summary.report}"
    )


@app.command()
def latency(config: ConfigOption = DEFAULT_CONFIG, limit: LimitOption = None) -> None:
    """Time answers to development questions with fresh model calls (costs money)."""
    with _reporting_errors():
        run = load_config(config)
        summary = run_latency(run, gemini_transport(), limit=limit)
    typer.echo(
        f"latency: {summary.measured} timed, {summary.reused} already timed, "
        f"{summary.failed} failed -> {summary.report}"
    )
    typer.echo(f"total spent so far: ${summary.spent_usd:.4f} of ${run.llm.budget_usd:.2f}")


@app.command(name="pack-cache")
def pack_response_cache(config: ConfigOption = DEFAULT_CONFIG) -> None:
    """Compress the cached model replies so that they can be committed."""
    with _reporting_errors():
        count, archive = pack(load_config(config))
    typer.echo(f"pack-cache: {count} replies -> {archive}")


@app.command()
def report(config: ConfigOption = DEFAULT_CONFIG, limit: LimitOption = None) -> None:
    """Build tables and figures from results. Needs no API key."""
    with _reporting_errors():
        summary = build_report(load_config(config), limit=limit)
    typer.echo(
        f"report: {summary.records}/{summary.planned} answers, "
        f"{summary.infrastructure} infrastructure failures -> {summary.directory}/summary.md"
    )


@app.command(name="all")
def run_all(config: ConfigOption = DEFAULT_CONFIG, limit: LimitOption = None) -> None:
    """Run every step in order, stopping at the first failure."""
    data(config)
    ingest(config)
    marts(config)
    layers(config)
    experiment(config, limit, dry_run=False)
    report(config, limit)
