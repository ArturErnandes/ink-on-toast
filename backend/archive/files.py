"""Freeze exactly the inputs used for one edition, including its local illustrations."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from common.edition import Issue, decode_document
from common.edition.blocks import Image


class ArchiveError(Exception):
    """Only diagnostics without source text, private paths or credentials."""


def _read(root: Path, relative: str) -> bytes:
    path = root
    if root.is_symlink():
        raise ArchiveError("Linked source directory.")
    for part in Path(relative).parts:
        path = path / part
        if path.is_symlink():
            raise ArchiveError("Linked source file or directory.")
    if not path.is_file():
        raise ArchiveError("Missing source file.")
    return path.read_bytes()


@dataclass(frozen=True, repr=False)
class Manuscript:
    original: bytes
    issue: Issue
    images: dict[str, bytes]

    @classmethod
    def read(cls, path: Path) -> "Manuscript":
        try:
            raw = _read(path.parent, path.name)
            document = decode_document(raw)
            # Only the archive accepts an unnumbered input. A complete numbered
            # document is still required by the layout engine and the public schema.
            issue = Issue.model_validate({"number": 1, **document})
            names = {
                block.path
                for story in issue.stories.values()
                for block in story.blocks
                if isinstance(block, Image)
            }
            images = {name: _read(path.parent, name) for name in sorted(names)}
            return cls(raw, issue, images)
        except (OSError, ValueError) as exc:
            raise ArchiveError("Invalid issue JSON or unavailable illustration.") from exc

    @property
    def digest(self) -> str:
        # The raw JSON fixes the ordered set of asset names. Each following
        # hash has a fixed length, so different file boundaries cannot collide.
        result = hashlib.sha256(self.original)
        for data in self.images.values():
            result.update(hashlib.sha256(data).digest())
        return result.hexdigest()

    def numbered(self, number: int) -> bytes:
        document = decode_document(self.original)
        if "number" in document:
            if self.issue.number != number:
                raise ArchiveError(f"Expected issue number {number:03d} or no number.")
            return self.original
        document["number"] = number
        return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode()

    def save(self, folder: Path, number: int) -> None:
        numbered = self.numbered(number)
        folder.mkdir(mode=0o700)
        (folder / "original.json").write_bytes(self.original)
        (folder / "issue.json").write_bytes(numbered)
        for name, data in self.images.items():
            dest = folder / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)

    @classmethod
    def restore(cls, folder: Path, number: int, digest: str) -> "Manuscript":
        source = cls.read(folder / "original.json")
        if source.digest != digest or _read(folder, "issue.json") != source.numbered(number):
            raise ArchiveError("Archive source integrity check failed.")
        return source
