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


def test_cli_seed_and_edit(db: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    seed = ["init", "--channel", "@test_feed", "ai", "3"]
    assert run(db, capsys, *seed) == {"added": 35, "total": 35}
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
    assert run(db, capsys, *seed) == {"added": 0, "total": 37}
    (item,) = run(db, capsys, "source", "list", "--key", "demo")
    assert (item["topics"], item["priority"], item["enabled"]) == (["ai", "tech"], 5, False)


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

    run(db, capsys, "init")

    def get(url: str, **kwargs: object) -> web.Page:
        if "openai.com" in url:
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
                "openai",
                "--source",
                "apple",
            ],
            db=db,
        )
        == 1
    )
    captured = capsys.readouterr()
    assert "hidden external payload" not in str(captured)
    assert {r["status"] for r in json.loads(captured.out)} == {"ok", "failed"}
    (row,) = run(db, capsys, "list", "--since", "2025-01-01T03:00:00+03:00", "--by", "received")
    assert row["title"] == "Stored" and row["sources"][0]["key"] == "apple"
    assert run(db, capsys, "list", "--topic", "ai", "--source", "apple") == [row]
    assert run(db, capsys, "list", "--source", "openai") == []
    with pytest.raises(SystemExit) as error:
        main(["collect", "--since", "2025-01-01"], db=db)
    assert error.value.code == 2
