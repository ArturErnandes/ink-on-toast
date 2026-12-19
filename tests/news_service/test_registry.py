from collections import Counter
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from common.news import Source, SourceTopic, Topic


def test_bootstrap_preserves_edits_and_private_choices(db: Engine) -> None:
    from news import registry as reg

    channels = [reg.channel(f"sample_{i}", "ai", 10 if not i else 0) for i in range(5)]
    assert reg.initialize(db, channels) == 39
    with Session(db) as session:
        sources = list(session.scalars(select(Source)))
        keys = {s.key for s in sources}
        assert keys.isdisjoint({"ai2", "latentspace"})
        assert "finextra" in keys
        assert len({s.url for s in sources}) == 39
        assert Counter(s.kind for s in sources) == {
            "feed": 27,
            "telegram": 5,
            "github": 1,
            "hf-daily": 1,
            "hf-trending": 1,
            "hf-models": 1,
            "hn": 1,
            "anthropic": 1,
            "meta": 1,
        }
        assert keys == set(session.scalars(select(SourceTopic.source_key)))
        assert sum(s.url == "https://huggingface.co/blog/feed.xml" for s in sources) == 1
        assert max(sources, key=lambda s: s.priority).name == "@sample_0"
    reg.edit_source(db, "openai", name="My lab", enabled=False, priority=9, topics=["tech"])
    reg.edit_topic(db, "ai", name="Машинное обучение", enabled=False)
    assert reg.initialize(db, channels) == 0
    item = reg.sources(db, "openai")[0]
    assert (item["name"], item["enabled"], item["priority"], item["topics"]) == (
        "My lab",
        False,
        9,
        ["tech"],
    )
    with Session(db) as session:
        ai = session.get(Topic, "ai")
        assert ai is not None and not ai.enabled and ai.name == "Машинное обучение"


def test_feed_configuration_is_atomic_and_invalidates_http_cache(db: Engine) -> None:
    from news import NewsError
    from news import registry as reg

    reg.add_topic(db, "chips", "Чипы")
    reg.add_feed(db, "lab", "Lab", "https://lab.example/news", ["chips"])
    with pytest.raises(NewsError):
        reg.add_feed(db, "copy", "Copy", "https://lab.example/news", ["chips"])
    with pytest.raises(NewsError):
        reg.edit_source(db, "lab", topics=["absent"], name="Not saved")
    with Session(db) as session, session.begin():
        source = session.get(Source, "lab")
        assert source and source.name == "Lab"
        source.etag = '"old"'
        source.last_success_at = datetime.now(UTC)
    reg.edit_source(db, "lab", url="https://lab.example/atom")
    with Session(db) as session:
        source = session.get(Source, "lab")
        assert source and source.url.endswith("/atom")
        assert source.etag is None and source.last_success_at is None


@pytest.mark.parametrize(
    "bad", ["https://t.me/+private", "name/path", "@id", "-notchannel", "t.me/test"]
)
def test_only_public_usernames_allowed(bad: str) -> None:
    from news import NewsError, registry

    with pytest.raises(NewsError):
        registry.channel(bad, "ai", 0)
