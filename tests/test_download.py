import io
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from factories import FakeBTS, default_files, flight_row, flights_zip, make_config

from aeroverse.errors import DataError
from aeroverse.ingest.download import (
    download_all,
    http_fetch,
    plan_files,
    read_checksums,
    sha256_of,
    verify_raw,
)

NAMES = ("flights_2025_01.zip", "flights_2025_02.zip", "lookup_airlines.csv")
JANUARY = "https://bts.test/2025_1.zip"


def _no_sleep(seconds: float) -> None:
    pass


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(JANUARY, code, "status", None, None)


class Flaky(FakeBTS):
    """Raises the queued errors for January before serving it."""

    def __init__(self, files: dict[str, bytes], errors: list[Exception]) -> None:
        super().__init__(files)
        self.errors = errors

    def __call__(self, url: str, destination: Path, timeout: float) -> None:
        if url == JANUARY and self.errors:
            self.calls.append(url)
            raise self.errors.pop(0)
        super().__call__(url, destination, timeout)


def test_plan_lists_months_and_lookups(tmp_path: Path) -> None:
    files = plan_files(make_config(tmp_path).source)
    assert tuple(f.name for f in files) == NAMES
    assert files[0].url == JANUARY
    assert (files[0].year, files[0].month) == (2025, 1)


def test_first_download_pins_checksums_and_rerun_is_a_no_op(tmp_path: Path) -> None:
    config, server = make_config(tmp_path), FakeBTS(default_files())
    first = download_all(config, fetcher=server, sleep=_no_sleep)
    assert first.downloaded == first.newly_pinned == NAMES
    pins = read_checksums(config.paths.checksums_file)
    assert pins[NAMES[0]] == sha256_of(config.paths.raw_dir / NAMES[0])

    server.calls.clear()
    second = download_all(config, fetcher=server, sleep=_no_sleep)
    assert second.reused == NAMES
    assert second.downloaded == second.newly_pinned == ()
    assert server.calls == []
    assert verify_raw(config) == pins


def test_changed_upstream_file_is_refused_until_repinned(tmp_path: Path) -> None:
    config, files = make_config(tmp_path), default_files()
    download_all(config, fetcher=FakeBTS(files), sleep=_no_sleep)
    pins = read_checksums(config.paths.checksums_file)
    target = config.paths.raw_dir / NAMES[0]
    target.unlink()
    files[JANUARY] = flights_zip([flight_row(day=9)])

    with pytest.raises(DataError, match=r"checksum mismatch.*--repin"):
        download_all(config, fetcher=FakeBTS(files), sleep=_no_sleep)
    assert not target.exists()
    assert not list(config.paths.raw_dir.glob("*.part"))
    assert read_checksums(config.paths.checksums_file) == pins

    report = download_all(config, repin=True, fetcher=FakeBTS(files), sleep=_no_sleep)
    assert report.newly_pinned == (NAMES[0],)


def test_local_corruption_is_detected(tmp_path: Path) -> None:
    config, server = make_config(tmp_path), FakeBTS(default_files())
    download_all(config, fetcher=server, sleep=_no_sleep)
    (config.paths.raw_dir / NAMES[2]).write_text("Code,Description\ntampered\n")
    with pytest.raises(DataError, match="delete it to download it again"):
        download_all(config, fetcher=server, sleep=_no_sleep)
    with pytest.raises(DataError, match="checksum mismatch"):
        verify_raw(config)


def test_transient_errors_are_retried_with_backoff(tmp_path: Path) -> None:
    server = Flaky(default_files(), [_http_error(503), TimeoutError("slow")])
    waits: list[float] = []
    report = download_all(make_config(tmp_path), fetcher=server, sleep=waits.append)
    assert report.downloaded == NAMES
    assert waits == [2.0, 4.0]


@pytest.mark.parametrize(
    ("errors", "attempts"),
    [([_http_error(404)], 1), ([_http_error(500)] * 3, 3)],
)
def test_permanent_failures_stop_with_the_file_and_url(
    tmp_path: Path, errors: list[Exception], attempts: int
) -> None:
    config, server = make_config(tmp_path), Flaky(default_files(), list(errors))
    with pytest.raises(DataError, match=rf"{NAMES[0]} failed after {attempts} attempt.*bts\.test"):
        download_all(config, fetcher=server, sleep=_no_sleep)
    assert server.calls.count(JANUARY) == attempts
    assert not (config.paths.raw_dir / NAMES[0]).exists()
    with pytest.raises(DataError, match="run the data step"):
        verify_raw(config)


@pytest.mark.parametrize(
    ("url", "payload", "message"),
    [
        (JANUARY, b"<html>not found</html>", "not a readable zip"),
        ("https://bts.test/airlines.csv", b"<html></html>", "not a BTS lookup"),
    ],
)
def test_wrong_content_is_never_saved(
    tmp_path: Path, url: str, payload: bytes, message: str
) -> None:
    config, files = make_config(tmp_path), default_files()
    files[url] = payload
    with pytest.raises(DataError, match=message):
        download_all(config, fetcher=FakeBTS(files), sleep=_no_sleep)
    assert len(list(config.paths.raw_dir.iterdir())) < len(NAMES)


def test_unpinned_file_and_bad_manifest(tmp_path: Path) -> None:
    config, server = make_config(tmp_path), FakeBTS(default_files())
    download_all(config, fetcher=server, sleep=_no_sleep)
    config.paths.checksums_file.write_text("# empty\n")
    with pytest.raises(DataError, match="no pinned checksum"):
        verify_raw(config)
    assert download_all(config, fetcher=server, sleep=_no_sleep).newly_pinned == NAMES
    config.paths.checksums_file.write_text("garbage\n")
    with pytest.raises(DataError, match="malformed at line 1"):
        read_checksums(config.paths.checksums_file)


class _Response(io.BytesIO):
    def __init__(self, body: bytes, length: int) -> None:
        super().__init__(body)
        self.headers = {"Content-Length": str(length)}


@pytest.mark.parametrize("declared", [5, 9])
def test_http_fetch_detects_truncation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, declared: int
) -> None:
    seen = {}

    def fake_urlopen(request: urllib.request.Request, timeout: float) -> _Response:
        seen["agent"] = request.get_header("User-agent")
        return _Response(b"hello", declared)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    target = tmp_path / "f"
    if declared == 5:
        http_fetch("https://bts.test/f", target, 1)
        assert target.read_bytes() == b"hello"
    else:
        with pytest.raises(OSError, match="truncated"):
            http_fetch("https://bts.test/f", target, 1)
    assert seen["agent"] == "aeroverse-data-fetch"
