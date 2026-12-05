"""Download raw BTS files and verify checksums.

BTS publishes no checksums, so the first verified download of a file pins its
SHA-256 in a manifest that is committed to Git. Every later download or reuse must
match the pin. A file only appears under its final name after it has been verified.
"""

import hashlib
import http.client
import shutil
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from aeroverse.config import RunConfig, SourceConfig
from aeroverse.errors import DataError
from aeroverse.logging import get_logger

log = get_logger(__name__)

USER_AGENT = "aeroverse-data-fetch"

# Writes the content at a URL to a path, giving up after a timeout in seconds.
Fetcher = Callable[[str, Path, float], None]


@dataclass(frozen=True)
class SourceFile:
    """One file to fetch. ``year`` and ``month`` are set for monthly flight files."""

    name: str
    url: str
    year: int | None = None
    month: int | None = None
    lookup: str | None = None


@dataclass(frozen=True)
class DownloadReport:
    downloaded: tuple[str, ...]
    reused: tuple[str, ...]
    newly_pinned: tuple[str, ...]


def plan_files(source: SourceConfig) -> list[SourceFile]:
    """List every file the configured months and lookups require."""
    flights = [
        SourceFile(
            name=f"flights_{year}_{month:02d}.zip",
            url=source.flights_url.format(year=year, month=month),
            year=year,
            month=month,
        )
        for year, month in source.months()
    ]
    lookups = [
        SourceFile(name=f"lookup_{key}.csv", url=url, lookup=key)
        for key, url in sorted(source.lookups.items())
    ]
    return flights + lookups


def sha256_of(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def read_checksums(path: Path) -> dict[str, str]:
    """Read a ``sha256sum`` style manifest. A missing manifest means nothing is pinned."""
    if not path.exists():
        return {}
    pins: dict[str, str] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 2 or len(parts[0]) != 64:
            raise DataError(f"checksum manifest {path} is malformed at line {number}")
        pins[parts[1]] = parts[0].lower()
    return pins


def write_checksums(path: Path, pins: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        "".join(f"{pins[name]}  {name}\n" for name in sorted(pins)), encoding="utf-8"
    )
    temporary.replace(path)


def http_fetch(url: str, destination: Path, timeout: float) -> None:
    """Stream ``url`` to ``destination`` and check that nothing was cut off."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        with destination.open("wb") as handle:
            shutil.copyfileobj(response, handle, length=1 << 20)
        expected = response.headers.get("Content-Length")
    actual = destination.stat().st_size
    if expected is not None and int(expected) != actual:
        raise OSError(f"truncated download: got {actual} of {expected} bytes")


def check_content(item: SourceFile, path: Path) -> None:
    """Reject files that are not what was asked for, such as an HTML error page."""
    if item.lookup is not None:
        with path.open("rb") as handle:
            if not handle.read(32).startswith(b"Code,Description"):
                raise DataError(f"{item.name} is not a BTS lookup table")
        return
    try:
        with zipfile.ZipFile(path) as archive:
            if not any(name.lower().endswith(".csv") for name in archive.namelist()):
                raise DataError(f"{item.name} contains no CSV file")
            broken = archive.testzip()
    except (zipfile.BadZipFile, OSError, EOFError) as exc:
        raise DataError(f"{item.name} is not a readable zip file: {exc}") from exc
    if broken is not None:
        raise DataError(f"{item.name} has a corrupt member: {broken}")


def _is_transient(error: Exception) -> bool:
    if isinstance(error, urllib.error.HTTPError):
        return error.code == 429 or error.code >= 500
    return True


def _fetch_verified(
    item: SourceFile,
    destination: Path,
    source: SourceConfig,
    fetcher: Fetcher,
    sleep: Callable[[float], None],
) -> Path:
    """Fetch into a ``.part`` file, retrying transient failures, and verify its content."""
    part = destination.with_name(destination.name + ".part")
    attempts = source.max_retries + 1
    for attempt in range(1, attempts + 1):
        try:
            fetcher(item.url, part, source.timeout_seconds)
            check_content(item, part)
            return part
        except (OSError, http.client.HTTPException, DataError) as exc:
            part.unlink(missing_ok=True)
            if attempt == attempts or not _is_transient(exc):
                raise DataError(
                    f"download of {item.name} failed after {attempt} attempt(s): {exc} "
                    f"(url {item.url})"
                ) from exc
            delay = source.initial_backoff_seconds * 2 ** (attempt - 1)
            log.warning(
                "download_retry", extra={"file": item.name, "attempt": attempt, "error": str(exc)}
            )
            sleep(delay)
    raise AssertionError("unreachable")


def _mismatch(item_name: str, pinned: str, actual: str, advice: str) -> DataError:
    return DataError(
        f"checksum mismatch for {item_name}: pinned {pinned[:12]}..., got {actual[:12]}.... "
        f"{advice}"
    )


def _obtain(
    item: SourceFile,
    raw_dir: Path,
    pin: str | None,
    repin: bool,
    source: SourceConfig,
    fetcher: Fetcher,
    sleep: Callable[[float], None],
) -> tuple[str, bool]:
    """Make one verified file present. Returns its checksum and whether it was downloaded."""
    destination = raw_dir / item.name
    if destination.exists() and not repin:
        actual = sha256_of(destination)
        if pin is None:
            check_content(item, destination)
        elif actual != pin:
            raise _mismatch(
                item.name,
                pin,
                actual,
                f"The local file {destination} changed; delete it to download it again.",
            )
        return actual, False
    part = _fetch_verified(item, destination, source, fetcher, sleep)
    actual = sha256_of(part)
    if pin is not None and actual != pin and not repin:
        part.unlink()
        raise _mismatch(
            item.name,
            pin,
            actual,
            "The published file differs from the pinned one; nothing was saved. "
            "To accept the new version, run the data command with --repin.",
        )
    part.replace(destination)
    log.info("downloaded", extra={"file": item.name, "bytes": destination.stat().st_size})
    return actual, True


def download_all(
    config: RunConfig,
    *,
    repin: bool = False,
    fetcher: Fetcher = http_fetch,
    sleep: Callable[[float], None] = time.sleep,
) -> DownloadReport:
    """Ensure every configured raw file is present and matches its pinned checksum.

    Verified files are kept when another one fails, so a rerun resumes where it stopped.
    """
    raw_dir = config.paths.raw_dir
    raw_dir.mkdir(parents=True, exist_ok=True)
    pins = read_checksums(config.paths.checksums_file)
    downloaded: list[str] = []
    reused: list[str] = []
    newly_pinned: list[str] = []
    failure: DataError | None = None

    with ThreadPoolExecutor(max_workers=config.source.workers) as pool:
        futures = {
            pool.submit(
                _obtain, item, raw_dir, pins.get(item.name), repin, config.source, fetcher, sleep
            ): item
            for item in plan_files(config.source)
        }
        for future in as_completed(futures):
            name = futures[future].name
            try:
                checksum, fetched = future.result()
            except CancelledError:
                continue
            except DataError as exc:
                log.error("download_failed", extra={"file": name, "error": str(exc)})
                failure = failure or exc
                for pending in futures:
                    pending.cancel()
                continue
            (downloaded if fetched else reused).append(name)
            if pins.get(name) != checksum:
                pins[name] = checksum
                newly_pinned.append(name)
                write_checksums(config.paths.checksums_file, pins)

    if failure is not None:
        raise failure
    return DownloadReport(
        tuple(sorted(downloaded)), tuple(sorted(reused)), tuple(sorted(newly_pinned))
    )


def verify_raw(config: RunConfig) -> dict[str, str]:
    """Check, without any network access, that every required file is present and pinned."""
    pins = read_checksums(config.paths.checksums_file)
    verified: dict[str, str] = {}
    for item in plan_files(config.source):
        path = config.paths.raw_dir / item.name
        if not path.exists():
            raise DataError(f"raw file {path} is missing; run the data step first")
        if item.name not in pins:
            raise DataError(f"raw file {item.name} has no pinned checksum; run the data step first")
        actual = sha256_of(path)
        if actual != pins[item.name]:
            raise _mismatch(
                item.name, pins[item.name], actual, f"Delete {path} and run the data step."
            )
        verified[item.name] = actual
    return verified
