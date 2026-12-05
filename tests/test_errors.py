from pathlib import Path

import pytest

from aeroverse.errors import AeroVerseError, DataError, LayerError, LLMError, ValidationError


@pytest.mark.parametrize("error", [DataError, LayerError, LLMError, ValidationError])
def test_typed_errors_share_a_base(error: type[AeroVerseError]) -> None:
    with pytest.raises(AeroVerseError, match="boom"):
        raise error("boom")


def test_layer_error_names_file_entry_and_field() -> None:
    error = LayerError(
        "missing formula", file="layers/curated/metrics.yaml", entry="on_time_rate", field="formula"
    )
    assert error.file == Path("layers/curated/metrics.yaml")
    assert str(error) == (
        "missing formula (file layers/curated/metrics.yaml, entry on_time_rate, field formula)"
    )


def test_layer_error_without_location() -> None:
    assert str(LayerError("empty layer")) == "empty layer"


def test_llm_error_flags_infrastructure_failures() -> None:
    assert LLMError("bad reply").infrastructure is False
    assert LLMError("rate limited", infrastructure=True).infrastructure is True
