"""Load everything the context builders draw on, once, at startup."""

from collections.abc import Iterable
from pathlib import Path

from aeroverse.config import RunConfig, Setup
from aeroverse.context.builders import Resources
from aeroverse.errors import ValidationError
from aeroverse.evalx.questions import load_questions
from aeroverse.layer.loader import load_layer
from aeroverse.marts.schema import read_column_notes, read_schema


def layer_directory(config: RunConfig, setup: Setup) -> Path | None:
    """The layer behind a setup, if it has one. D-raw and D-reviewed select setup D's two."""
    return {
        Setup.C: config.paths.curated_layer_dir,
        Setup.F: config.paths.curated_layer_dir,
        Setup.D_RAW: config.paths.drafted_layer_dir,
        Setup.D_REVIEWED: config.paths.reviewed_layer_dir,
    }.get(setup)


def load_resources(config: RunConfig, setups: Iterable[Setup] | None = None) -> Resources:
    """Resources for ``setups`` (default: those of the run), failing on any invalid layer."""
    setups = tuple(config.experiment.setups if setups is None else setups)
    schema = read_schema(config.paths.database)
    layers = {}
    for setup in setups:
        directory = layer_directory(config, setup)
        if directory is not None:
            layers[setup] = load_layer(directory, schema)
    examples = ()
    if Setup.E in setups:
        # Few-shot examples come from the development file and nowhere else.
        by_id = {q.id: q for q in load_questions(config.paths.dev_questions_file)}
        missing = [i for i in config.experiment.fewshot_ids if i not in by_id]
        if missing:
            raise ValidationError(f"few-shot ids not in the development set: {', '.join(missing)}")
        examples = tuple(by_id[i] for i in config.experiment.fewshot_ids)
        unusable = [q.id for q in examples if q.should_refuse]
        if unusable:
            raise ValidationError(f"few-shot questions need reference SQL: {', '.join(unusable)}")
    return Resources(
        schema,
        read_column_notes(),
        layers,
        examples,
        config.retrieval.threshold,
        config.retrieval.max_entries,
        tuple(sorted({year for year, _ in config.source.months()})),
    )
