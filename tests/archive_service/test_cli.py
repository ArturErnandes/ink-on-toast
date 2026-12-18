import json
from pathlib import Path

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from archive import __main__ as cli
from archive import storage
from common.print_job import PrintJob, State

from .press import Press


@pytest.fixture
def ready_cli(db: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Press:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "create_engine", lambda *a, **k: db)
    press = Press()
    monkeypatch.setattr(storage, "render", press)
    return press


def test_cli_history_listing_correction_and_exact_pdf(
    ready_cli: Press, manuscript: Path, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    assert cli.main(["next"]) == 0
    assert json.loads(capsysbinary.readouterr().out) == {
        "number": 1,
        "period_start": None,
        "reserved": False,
    }
    assert cli.main(["list"]) == 0
    assert json.loads(capsysbinary.readouterr().out) == []
    ready_cli.failure = "draft"
    assert cli.main(["publish", str(manuscript)]) == 1
    assert not capsysbinary.readouterr().out
    ready_cli.failure = None
    assert cli.main(["retry", "001"]) == 0
    assert json.loads(capsysbinary.readouterr().out)["number"] == 1
    doc = json.loads(manuscript.read_bytes())
    doc["stories"]["lynx"]["headline"] = "Закрытая правка"
    manuscript.write_text(json.dumps(doc))
    assert cli.main(["correct", "1", str(manuscript)]) == 0
    assert json.loads(capsysbinary.readouterr().out)["corrects"] == 1
    assert cli.main(["list", "--limit", "1"]) == 0
    items = json.loads(capsysbinary.readouterr().out)
    assert len(items) == 1 and items[0]["number"] == 2
    assert cli.main(["list", "--before", "2"]) == 0
    assert [i["number"] for i in json.loads(capsysbinary.readouterr().out)] == [1]
    assert cli.main(["show", "1"]) == 0
    issue = json.loads(capsysbinary.readouterr().out)
    assert issue["state"] == "ready" and issue["corrections"] == [2]
    assert issue["folder"] == "data/archive/001"
    assert issue["date"] == "2026-12-18" and issue["format"] == "digest"
    assert issue["period"] == {
        "start": "2026-12-12T00:00:00+03:00",
        "end": "2026-12-18T10:00:00+03:00",
    }
    assert issue["print_job"] is None
    assert [event["state"] for event in issue["history"]] == [
        "building",
        "failed",
        "building",
        "staged",
        "ready",
    ]
    assert all(event["at"] and event["source_sha256"] for event in issue["history"])
    assert "Закрытая правка" not in json.dumps(issue, ensure_ascii=False)
    assert cli.main(["pdf", "001"]) == 0
    assert capsysbinary.readouterr().out == Path("data/archive/001/issue.pdf").read_bytes()
    assert ready_cli.calls == [1, 1, 2]


@pytest.mark.parametrize("match", [False, True])
def test_delivery_requires_same_number_and_pdf_and_never_changes_readiness(
    db: Engine, ready_cli: Press, manuscript: Path, capsys: pytest.CaptureFixture[str], match: bool
) -> None:
    assert cli.main(["publish", str(manuscript)]) == 0
    digest = json.loads(capsys.readouterr().out)["pdf_sha256"]
    with Session(db) as session:
        session.add(
            PrintJob(
                issue_number=1,
                pdf_sha256=digest if match else "0" * 64,
                printer="EPSON_L18050",
                state=State.ABORTED,
                cups_job_id=78,
            )
        )
        session.commit()
    assert cli.main(["show", "1"]) == 0
    item = json.loads(capsys.readouterr().out)
    assert item["state"] == "ready"
    assert item["print_conflict"] is not match
    if match:
        assert item["print_job"]["state"] == "aborted"
        assert item["print_job"]["cups_job_id"] == 78
    else:
        assert item["print_job"] is None
    assert cli.main(["next"]) == 0
    assert json.loads(capsys.readouterr().out)["number"] == 2
    assert ready_cli.calls == [1]


@pytest.mark.parametrize("args", [["retry", "0"], ["pdf", "-1"], ["list", "--limit", "101"]])
def test_bad_arguments_are_refused(args: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 2


def test_missing_credentials_do_not_leak_content(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    assert cli.main(["publish", "personal-name.json"]) == 1
    output = capsys.readouterr()
    assert not output.out
    assert "personal-name" not in output.err + caplog.text
    assert "Traceback" not in output.err
