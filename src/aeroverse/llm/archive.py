"""A compressed, committed copy of the response cache.

With it, a fresh clone reproduces the published runs without an API key and without
spending anything. Only cached replies go in; the spend ledger stays on the machine that
paid, and the API key is never part of the cache.
"""

import gzip
import io
import re
import tarfile
from pathlib import Path

from aeroverse.config import RunConfig
from aeroverse.errors import DataError, ValidationError
from aeroverse.logging import get_logger

log = get_logger(__name__)

ENTRY = re.compile(r"[0-9a-f]{2}/[0-9a-f]{64}\.json")


def pack_cache(cache_dir: Path, archive: Path) -> int:
    """Write every cached reply to ``archive``. The same cache gives the same bytes."""
    names = sorted(
        name
        for path in cache_dir.glob("*/*.json")
        if ENTRY.fullmatch(name := path.relative_to(cache_dir).as_posix())
    )
    if not names:
        raise DataError(f"there are no cached replies under {cache_dir}")
    archive.parent.mkdir(parents=True, exist_ok=True)
    temporary = archive.with_name(archive.name + ".tmp")
    with (
        temporary.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed,
        tarfile.open(fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT) as tar,
    ):
        for name in names:
            content = (cache_dir / name).read_bytes()
            member = tarfile.TarInfo(name)  # fixed owner and time, for stable bytes
            member.size = len(content)
            tar.addfile(member, io.BytesIO(content))
    temporary.replace(archive)
    return len(names)


def pack(config: RunConfig) -> tuple[int, Path]:
    archive = config.paths.cache_archive
    if archive is None:
        raise ValidationError("the run config sets no paths.cache_archive")
    return pack_cache(config.paths.cache_dir, archive), archive


def restore_cache(archive: Path, cache_dir: Path) -> int:
    """Add the replies of ``archive`` that the cache lacks. Existing entries are kept."""
    if not archive.exists():
        return 0
    added = 0
    try:
        with tarfile.open(archive, mode="r:gz") as tar:
            for member in tar:
                # Names are checked and files written by us, so nothing can escape the cache.
                if not (member.isfile() and ENTRY.fullmatch(member.name)):
                    raise DataError(f"{archive} holds an unexpected entry: {member.name!r}")
                target = cache_dir / member.name
                if target.exists():
                    continue
                content = tar.extractfile(member).read()
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_suffix(".tmp")
                temporary.write_bytes(content)
                temporary.replace(target)
                added += 1
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise DataError(f"cannot restore the response cache from {archive}: {exc}") from exc
    if added:
        log.info("cache_restored", extra={"entries": added, "archive": archive})
    return added
