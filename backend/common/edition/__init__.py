"""Load a self-contained newspaper issue without a database or network."""

import json
from pathlib import Path

from .blocks import Image
from .issue import Issue

__all__ = ["Issue", "load_issue"]


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate key in issue JSON")
    return data


def load_issue(path: Path) -> Issue:
    """Validate the document, then resolve each image relative to its issue."""
    raw = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_keys)
    issue = Issue.model_validate(raw)
    root = path.parent.resolve()
    for key, story in issue.stories.items():
        for block in story.blocks:
            if isinstance(block, Image):
                asset = (root / block.path).resolve()
                if not asset.is_relative_to(root) or not asset.is_file():
                    raise ValueError(f"stories.{key}: missing or external image {block.path}")
    return issue
