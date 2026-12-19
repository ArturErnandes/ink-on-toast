from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from common.news import Source


def test_empty_init_never_adds_or_overwrites_user_choices(db: Engine) -> None:
    from news import registry as reg

    assert reg.initialize(db) == 0
    assert reg.topics(db) == reg.sources(db) == []
    reg.add_topic(db, "lab", "Research")
    reg.add_feed(db, "reports", "Reports", "https://lab.example/news", ["lab"])
    reg.edit_source(db, "reports", name="My lab", enabled=False, priority=9)
    reg.edit_topic(db, "lab", name="Исследования", enabled=False)
    with Session(db) as session, session.begin():
        source = session.get(Source, "reports")
        assert source is not None
        source.last_success_at = datetime(2026, 2, 3, tzinfo=UTC)
        source.etag = '"saved"'
    before = reg.sources(db)
    assert reg.initialize(db) == 0
    original = reg.SourceSpec("reports", "Reports", "https://lab.example/news", ("lab",))
    assert reg.initialize(db, [original], topics={"lab": "Research"}) == 0
    assert reg.sources(db) == before
    assert reg.topics(db) == [{"key": "lab", "name": "Исследования", "enabled": False}]
    with Session(db) as session:
        source = session.get(Source, "reports")
        assert source is not None and source.etag == '"saved"'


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
