"""Command-line entry point. It only parses arguments; the logic lives in the modules."""

from pathlib import Path
from typing import Annotated

import typer

app = typer.Typer(help="AeroVerse pipeline and experiment commands.", no_args_is_help=True)

DEFAULT_CONFIG = Path("configs/final.yaml")

ConfigOption = Annotated[Path, typer.Option("--config", help="Run config YAML.")]
LimitOption = Annotated[
    int | None, typer.Option("--limit", min=1, help="Only the first N questions (smoke runs).")
]


def _not_implemented(step: str) -> None:
    typer.echo(f"{step}: not implemented yet")


@app.command()
def data(config: ConfigOption = DEFAULT_CONFIG) -> None:
    """Download the raw BTS files and verify checksums."""
    _not_implemented("data")


@app.command()
def ingest(config: ConfigOption = DEFAULT_CONFIG) -> None:
    """Load raw files to Parquet and run the data-quality contracts."""
    _not_implemented("ingest")


@app.command()
def marts(config: ConfigOption = DEFAULT_CONFIG) -> None:
    """Build the DuckDB star schema."""
    _not_implemented("marts")


@app.command()
def layers(config: ConfigOption = DEFAULT_CONFIG) -> None:
    """Validate and prepare the semantic layers."""
    _not_implemented("layers")


@app.command()
def experiment(config: ConfigOption = DEFAULT_CONFIG, limit: LimitOption = None) -> None:
    """Run the experiment grid."""
    _not_implemented("experiment")


@app.command()
def report(config: ConfigOption = DEFAULT_CONFIG) -> None:
    """Build tables and figures from results."""
    _not_implemented("report")


@app.command(name="all")
def run_all(config: ConfigOption = DEFAULT_CONFIG, limit: LimitOption = None) -> None:
    """Run every step in order."""
    _not_implemented("all")
