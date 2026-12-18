"""Publish a verified folder with a single rename on the archive filesystem."""

import fcntl
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from common.archived_edition import Edition
from layout.__main__ import build as render
from printing.release import Release, load_release

from .files import ArchiveError, Manuscript


@contextmanager
def writer(root: Path) -> Iterator[None]:
    # The Pi has a single local archive. The OS drops this lock even when a
    # publisher dies between commits. Readers do not have to wait for Chromium.
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _sync(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _pending(root: Path, edition: Edition) -> Path:
    return root / f".{edition.number:03d}-{edition.source_sha256}"


def _final(root: Path, edition: Edition) -> Path:
    return root / f"{edition.number:03d}"


def _source(folder: Path, edition: Edition) -> None:
    if folder.is_symlink() or not folder.is_dir():
        raise ArchiveError("Missing or linked edition folder.")
    Manuscript.restore(folder / "source", edition.number, edition.source_sha256)


def reserve(root: Path, edition: Edition, source: Manuscript) -> None:
    # Freeze all assets before committing the reservation. An interrupted or
    # superseded draft can never replace an existing numbered edition.
    final = _final(root, edition)
    if final.exists() or final.is_symlink():
        raise ArchiveError("Archive number already in use on disk.")
    work = _pending(root, edition)
    if not work.exists() and not work.is_symlink():
        with TemporaryDirectory(dir=root) as temp:
            folder = Path(temp) / "pending"
            folder.mkdir(mode=0o700)
            source.save(folder / "source", edition.number)
            for directory, _, files in folder.walk(top_down=False):
                for name in files:
                    _sync(directory / name)
                _sync(directory)
            folder.rename(work)
        _sync(root)
    _source(work, edition)


def _release(folder: Path, edition: Edition) -> Release:
    try:
        release = load_release(folder, require_checksum=True)
    except (OSError, ValueError) as exc:
        raise ArchiveError("Invalid archive PDF or layout report.") from exc
    if release.number != edition.number:
        raise ArchiveError("Unexpected issue number in layout report.")
    return release


def stage(root: Path, edition: Edition) -> Release:
    work = _pending(root, edition)
    _source(work, edition)
    with TemporaryDirectory(dir=root) as temp:
        run = render(work / "source/issue.json", Path(temp))
        if run is None:
            raise ArchiveError(f"Issue {edition.number:03d} could not be rendered.")
        if run.errors:
            draft = root / f".draft-{edition.number:03d}-{Path(temp).name}"
            run.folder.rename(draft)
            raise ArchiveError(
                f"Issue {edition.number:03d} failed layout checks. See {draft.name}/report.json."
            )
        for name in ("issue.pdf", "report.json"):
            (run.folder / name).replace(work / name)
            _sync(work / name)
        _sync(work)
    return _release(work, edition)


def _verified(folder: Path, edition: Edition) -> Release:
    _source(folder, edition)
    release = _release(folder, edition)
    if release.digest != edition.pdf_sha256 or release.pages != edition.pages:
        raise ArchiveError("PDF differs from the verified edition.")
    return release


def finish(root: Path, edition: Edition) -> None:
    # STAGED is durable before this call. On retry the final folder may
    # already exist, but must match the database before we can mark it ready.
    final = _final(root, edition)
    if not final.exists() and not final.is_symlink():
        work = _pending(root, edition)
        _verified(work, edition)
        work.rename(final)
    else:
        _verified(final, edition)
    _sync(root)


def read(root: Path, edition: Edition) -> Release:
    return _verified(_final(root, edition), edition)
