"""Find API keys and other secrets in files and in the Git history.

A finding names the place and the kind of secret, never the value, so that a log of a
failed check does not leak it again.
"""

import gzip
import re
import subprocess
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from aeroverse.errors import ValidationError

PATTERNS = {
    "Google API key": re.compile(rb"AIza[0-9A-Za-z_\-]{35}"),
    "Google auth key": re.compile(rb"(?<![0-9A-Za-z_\-])AQ\.[0-9A-Za-z_\-]{30,}"),
    "filled-in GEMINI_API_KEY": re.compile(
        rb"GEMINI_API_KEY[ \t]*=[ \t]*[\"']?[0-9A-Za-z_.\-]{20,}"
    ),
    "GitHub token": re.compile(rb"(?<![0-9A-Za-z_])gh[pousr]_[0-9A-Za-z]{36,}"),
    "AWS access key": re.compile(rb"(?<![0-9A-Z])AKIA[0-9A-Z]{16}(?![0-9A-Z])"),
    "private key": re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}
COMMIT = b"commit:"


@dataclass(frozen=True)
class Finding:
    place: str  # a file and line, or a commit
    kind: str

    def __str__(self) -> str:
        return f"{self.place}: {self.kind}"


def _kinds(line: bytes) -> list[str]:
    return [kind for kind, pattern in PATTERNS.items() if pattern.search(line)]


def _git(root: Path, *arguments: str) -> bytes:
    try:
        done = subprocess.run(["git", *arguments], cwd=root, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValidationError(f"git {arguments[0]} failed in {root}: {exc}") from exc
    return done.stdout


def _content(path: Path) -> bytes:
    data = path.read_bytes()
    if path.suffix != ".gz":
        return data
    try:
        return gzip.decompress(data)
    except (OSError, EOFError, zlib.error):
        return data


def tracked_files(root: Path) -> list[Path]:
    names = _git(root, "ls-files", "-z").split(b"\0")
    return [root / name.decode() for name in names if name]


def scan_files(paths: Iterable[Path]) -> list[Finding]:
    """Look through files as they are now; compressed ones are opened first."""
    found = []
    for path in paths:
        if not path.is_file():
            continue
        for number, line in enumerate(_content(path).split(b"\n"), start=1):
            found += [Finding(f"{path}:{number}", kind) for kind in _kinds(line)]
    return found


def scan_history(root: Path) -> list[Finding]:
    """Look through every line any commit added or removed, on every branch."""
    log = _git(root, "log", "--all", "--patch", "--no-color", "--unified=0", "--format=commit:%h")
    found: dict[Finding, None] = {}  # ordered, and each commit and kind once
    commit = ""
    for line in log.split(b"\n"):
        if line.startswith(COMMIT):
            commit = line.removeprefix(COMMIT).decode()
            continue
        found.update(dict.fromkeys(Finding(f"commit {commit}", kind) for kind in _kinds(line)))
    return list(found)


def check(root: Path, files: Iterable[Path] = (), *, history: bool = False) -> int:
    """Scan ``files``, or every tracked file, and optionally the history. Return how many
    files were read; raise ValidationError if anything that looks like a secret is there.
    """
    chosen = list(files) or tracked_files(root)
    found = scan_files(chosen)
    if history:
        found += scan_history(root)
    if found:
        listed = "\n".join(f"  {finding}" for finding in found[:50])
        raise ValidationError(f"{len(found)} possible secrets found:\n{listed}")
    return len(chosen)
