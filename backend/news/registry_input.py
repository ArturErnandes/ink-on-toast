"""Read an explicit, one-time registry import. Never log the submitted JSON."""

import json
from typing import TextIO

from . import NewsError
from .registry import SourceSpec, channel

_MAX_CHARS = 1_048_576
_WEB_KINDS = {"feed", "github", "hn", "hf-daily", "hf-trending", "hf-models", "anthropic", "meta"}


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise NewsError("Duplicate field in registry JSON.")
    return fields


def _source(row: object) -> SourceSpec:
    if not isinstance(row, dict) or row.keys() - {
        "key",
        "name",
        "url",
        "topics",
        "kind",
        "priority",
    }:
        raise NewsError("Invalid source fields.")
    key, name, url = row.get("key"), row.get("name"), row.get("url")
    topics = row.get("topics")
    kind, priority = row.get("kind", "feed"), row.get("priority", 0)
    if (
        not isinstance(key, str)
        or not isinstance(name, str)
        or not isinstance(url, str)
        or not isinstance(topics, list)
        or not topics
        or not all(isinstance(t, str) for t in topics)
        or not isinstance(kind, str)
        or kind not in _WEB_KINDS
        or not isinstance(priority, int)
    ):
        raise NewsError("Expected a web source with a key, name, URL and topic keys.")
    return SourceSpec(key, name, url, tuple(topics), kind, priority)


def _channel(row: object) -> SourceSpec:
    if not isinstance(row, dict) or row.keys() - {"username", "topic", "priority"}:
        raise NewsError("Invalid channel fields.")
    user, topic, priority = row.get("username"), row.get("topic"), row.get("priority", 0)
    if not isinstance(user, str) or not isinstance(topic, str) or not isinstance(priority, int):
        raise NewsError("Expected a channel username, topic key and optional priority.")
    return channel(user, topic, priority)


def read_registry(stream: TextIO) -> tuple[dict[str, str], list[SourceSpec]]:
    try:
        raw = stream.read(_MAX_CHARS + 1)
        if len(raw) > _MAX_CHARS:
            raise NewsError("Registry input is too large.")
        data = json.loads(raw, object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError) as exc:
        raise NewsError("Expected registry JSON on stdin.") from exc
    if not isinstance(data, dict) or data.keys() - {"topics", "sources", "channels"}:
        raise NewsError("Expected a registry object with topics, sources or channels.")
    topics = data.get("topics", {})
    sources, channels = data.get("sources", []), data.get("channels", [])
    if not isinstance(topics, dict) or not all(isinstance(v, str) for v in topics.values()):
        raise NewsError("Expected topic keys mapped to names.")
    if not isinstance(sources, list) or not isinstance(channels, list):
        raise NewsError("Expected source and channel lists.")
    specs = [_source(row) for row in sources]
    specs.extend(_channel(row) for row in channels)
    if len({s.key for s in specs}) != len(specs) or len({s.url for s in specs}) != len(specs):
        raise NewsError("Duplicate source key or URL in registry input.")
    return topics, specs
