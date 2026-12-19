import io
import json
import sys
from typing import Any

import pytest
from sqlalchemy import Engine

from news import web


def run(db: Engine, out: pytest.CaptureFixture[str], *args: str) -> Any:
    from news.__main__ import main

    assert main(list(args), db=db) == 0
    return json.loads(out.readouterr().out)


def test_cli_empty_init_and_explicit_additions(
    db: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(db, capsys, "init") == {"added": 0, "total": 0}
    assert run(db, capsys, "topic", "list") == []
    assert run(db, capsys, "source", "list") == []
    assert run(db, capsys, "collect") == []
    run(db, capsys, "topic", "add", "ai", "Research")
    run(db, capsys, "topic", "add", "tech", "Tools")
    seed = ["init", "--channel", "@test_feed", "ai", "3"]
    assert run(db, capsys, *seed) == {"added": 1, "total": 1}
    run(db, capsys, "topic", "add", "music", "Музыка")
    run(db, capsys, "topic", "set", "music", "--disable")
    assert any(t["name"] == "Музыка" and not t["enabled"] for t in run(db, capsys, "topic", "list"))
    run(db, capsys, "source", "add-feed", "demo", "News", "https://feeds.example.org/rss", "music")
    run(
        db,
        capsys,
        "source",
        "set",
        "demo",
        "--topics",
        "tech",
        "ai",
        "--priority",
        "5",
        "--disable",
    )
    run(db, capsys, "source", "add-channel", "another_feed", "tech")
    assert run(db, capsys, *seed) == {"added": 0, "total": 3}
    (item,) = run(db, capsys, "source", "list", "--key", "demo")
    assert (item["topics"], item["priority"], item["enabled"]) == (["ai", "tech"], 5, False)


def test_cli_import_is_explicit_and_keeps_edits(
    db: Engine, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    data = {
        "topics": {"local": "События", "labs": "Labs"},
        "sources": [
            {"key": "lab", "name": "Lab", "url": "https://lab.example/rss", "topics": ["labs"]},
            {
                "key": "projects",
                "name": "Projects",
                "url": "https://code.example/trending",
                "topics": ["local", "labs"],
                "kind": "github",
            },
        ],
        "channels": [{"username": "@sample_test", "topic": "local", "priority": 10}],
    }

    def load() -> Any:
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(data)))
        return run(db, capsys, "init", "--stdin")

    assert load() == {"added": 3, "total": 3}
    sources = run(db, capsys, "source", "list")
    assert [(s["key"], s["kind"]) for s in sources] == [
        ("tg-sample_test", "telegram"),
        ("lab", "feed"),
        ("projects", "github"),
    ]
    assert sources[0]["priority"] == 10 and sources[2]["topics"] == ["labs", "local"]
    run(db, capsys, "topic", "set", "local", "--name", "Events", "--disable")
    run(db, capsys, "source", "set", "lab", "--topics", "local", "--disable")
    before = run(db, capsys, "source", "list")
    assert load() == {"added": 0, "total": 3}
    assert run(db, capsys, "source", "list") == before
    assert run(db, capsys, "topic", "list")[-1] == {
        "key": "local",
        "name": "Events",
        "enabled": False,
    }


@pytest.mark.parametrize(
    "invalid",
    [
        {"topics": ["unknown"]},
        {"topics": ["\x00"]},
        {"key": "x"},
        {"url": "https://x.example/rss"},
        {"kind": "unsupported"},
        {"kind": "telegram"},
        {"url": "http://localhost/private"},
        {"priority": True},
        {"topics": "local"},
        {"extra": "typo"},
    ],
)
def test_invalid_import_is_atomic_and_private(
    db: Engine,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    invalid: dict[str, object],
) -> None:
    from news.__main__ import main

    source = {"key": "x", "name": "Private", "url": "https://x.example/rss", "topics": ["local"]}
    bad = {**source, "key": "y", "url": "https://y.example/rss", **invalid}
    data = {"topics": {"local": "Private"}, "sources": [source, bad]}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(data)))
    assert main(["init", "--stdin"], db=db) == 1
    assert "Private" not in str(capsys.readouterr())
    assert run(db, capsys, "topic", "list") == []
    assert run(db, capsys, "source", "list") == []


@pytest.mark.parametrize(
    "payload",
    [
        "not JSON",
        '{"topics": {"demo": "Name", "demo": "Other name"}}',
        '{"channels": [{"username": "example_news", "topic": "sample", "priority": false}]}',
        '{"channels": [{"username": "private/link", "topic": "sample"}]}',
        '{"source": []}',
        " " * 1_048_577,
    ],
    ids=["json", "duplicate-topic", "priority", "username", "unknown-key", "too-large"],
)
def test_invalid_registry_input(payload: str) -> None:
    from news import NewsError
    from news.registry_input import read_registry

    with pytest.raises(NewsError):
        read_registry(io.StringIO(payload))


def test_cli_reads_private_prompt_from_stdin(
    db: Engine,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    prompt = "Personal question"
    monkeypatch.setattr(sys, "stdin", io.StringIO(prompt + "\n"))
    pending = run(db, capsys, "research", "suggest", "--key", "test_1")
    assert prompt not in str(pending) and pending["state"] == "unconfirmed"
    assert run(db, capsys, "research", "next") is None
    number = str(pending["id"])
    saved = run(db, capsys, "research", "confirm", number)
    assert saved["state"] == "queued"
    assert run(db, capsys, "research", "next") == saved
    assert run(db, capsys, "research", "list") == [saved]
    assert prompt not in caplog.text
    assert run(db, capsys, "research", "show", number)["prompt"] == prompt
    run(db, capsys, "research", "cancel", number)
    assert not run(db, capsys, "research", "next")


def test_cli_partial_failure_reports_progress_and_keeps_success(
    db: Engine, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from news.__main__ import main

    run(db, capsys, "topic", "add", "lab", "Laboratory")
    for key in ("failing", "working"):
        run(db, capsys, "source", "add-feed", key, key, f"https://{key}.example/rss", "lab")

    def get(url: str, **kwargs: object) -> web.Page:
        if url == "https://failing.example/rss":
            raise RuntimeError("hidden external payload")
        body = b"<rss version='2.0'><channel><item><link>https://lab.example.com/doc</link>"
        return web.Page(body + b"<title>Stored</title></item></channel></rss>", url)

    monkeypatch.setattr(web, "fetch", get)
    assert (
        main(
            [
                "collect",
                "--since",
                "2025-01-01T00:00:00Z",
                "--source",
                "failing",
                "--source",
                "working",
            ],
            db=db,
        )
        == 1
    )
    captured = capsys.readouterr()
    assert "hidden external payload" not in str(captured)
    assert {r["status"] for r in json.loads(captured.out)} == {"ok", "failed"}
    (row,) = run(db, capsys, "list", "--since", "2025-01-01T03:00:00+03:00", "--by", "received")
    assert row["title"] == "Stored" and row["sources"][0]["key"] == "working"
    assert run(db, capsys, "list", "--topic", "lab", "--source", "working") == [row]
    assert run(db, capsys, "list", "--source", "failing") == []
    with pytest.raises(SystemExit) as error:
        main(["collect", "--since", "2025-01-01"], db=db)
    assert error.value.code == 2
