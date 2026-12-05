"""Typed errors. Everything AeroVerse raises on purpose derives from AeroVerseError."""

from pathlib import Path


class AeroVerseError(Exception):
    """Base class for expected, explainable failures."""


class DataError(AeroVerseError):
    """Raw or derived data cannot be trusted: download, checksum, load or contract failure."""


class LayerError(AeroVerseError):
    """A semantic layer file is invalid. The message names the file, entry and field."""

    def __init__(
        self,
        message: str,
        *,
        file: Path | str | None = None,
        entry: str | None = None,
        field: str | None = None,
    ) -> None:
        self.file = None if file is None else Path(file)
        self.entry = entry
        self.field = field
        parts = [("file", self.file), ("entry", entry), ("field", field)]
        where = ", ".join(f"{label} {value}" for label, value in parts if value is not None)
        super().__init__(f"{message} ({where})" if where else message)


class LLMError(AeroVerseError):
    """A model call failed.

    ``infrastructure`` marks failures such as exhausted rate-limit retries, which
    must be counted separately and never scored as a wrong answer.
    """

    def __init__(self, message: str, *, infrastructure: bool = False, fatal: bool = False) -> None:
        self.infrastructure = infrastructure
        self.fatal = fatal  # continuing the run would be pointless or unsafe
        self.responses: list = []  # replies already received, when there were any
        super().__init__(message)


class ValidationError(AeroVerseError):
    """Input failed validation, for example a run config or a generated SQL statement."""
