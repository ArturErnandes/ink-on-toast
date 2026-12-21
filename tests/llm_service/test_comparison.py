"""Paired trials exercise the actual checkpoints, guards, reports and offline reader."""

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from local_llm import editorial, engine, trial, writing
from local_llm.cases import Task
from local_llm.engine import Answer
from local_llm.guard import MemoryGuard
from local_llm.models import Model

WRITE = {
    "action": "write",
    "title": "Свет",
    "body": "Вышло обновление. Сроки известны.",
    "sources": [1],
}
QWEN = "qwen35_4b"
BASE = "writing-01"
NAME = "editorial-01"


def reply(value: dict[str, Any]) -> Answer:
    return Answer(60.0, 100, 30, 40000, 20000, value, None)


def baseline(root: Path) -> Path:
    old = root / BASE
    old.mkdir()
    original = trial.Checkpoint.open(old, 3, 2048, "writing")
    original.answers[QWEN] = {
        task.key: reply(editorial.SKIP if task.story and task.story.defer else WRITE)
        for task in writing.TASKS
    }
    original.save(old)
    return old / "checkpoint.json"


@pytest.fixture
def pi(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def verify(path: Path, model: Model) -> Path:
        assert model.key == QWEN
        return path / model.filename

    @contextmanager
    def server(weights: Path, threads: int, context: int, *, guard: MemoryGuard) -> Iterator[int]:
        assert isinstance(guard, MemoryGuard) and (threads, context) == (3, 2048)
        assert weights.name == "Qwen3.5-4B-Q3_K_S.gguf"
        yield 123

    def generate(task: Task) -> Answer:
        calls.append(task.key)
        phase, n = task.key.split("-")
        data: dict[str, Any]
        if phase == "story":
            data = WRITE
        elif phase == "facts":
            data = {"facts": [] if n in {"04", "11", "14", "18", "20", "24"} else ["A"]}
        elif phase in ("draft", "edit"):
            data = {"title": "Свет", "body": "<img src=x> Текст. Детали известны.", "used": ["A"]}
        elif phase == "check" and n == "01":
            data = {"verdict": "revise", "note": "<script>тайная правка</script>"}
        elif phase == "check" and n == "21":
            data = {"verdict": "reject", "note": "Сомнения"}
        else:
            assert phase in ("check", "recheck")
            data = {"verdict": "accept", "note": ""}
        return reply(task.checked(data))

    monkeypatch.setattr(trial, "verify", verify)
    monkeypatch.setattr(engine, "server", server)
    monkeypatch.setattr(engine, "generate", generate)
    return calls


def compare(root: Path, stage: str = "run", source: str | None = BASE) -> int:
    return trial.run(stage, root, root / NAME, suite="editorial", baseline=source)


def test_paired_trial_reuses_18_direct_answers_but_never_their_prompts_as_evidence(
    tmp_path: Path, pi: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    old = baseline(tmp_path)
    before = old.read_bytes()
    target = tmp_path / NAME
    assert compare(tmp_path, "probe") == 0
    assert pi == ["facts-01", "draft-01", "check-01", "edit-01", "recheck-01", "facts-04"]
    assert not (target / "blind.html").exists()
    assert "2/2" in (target / "report.md").read_text()
    assert compare(tmp_path) == 0
    assert old.read_bytes() == before
    assert [key for key in pi if key.startswith("story-")] == [f"story-{n}" for n in range(19, 25)]
    assert len(pi) == 6 + 24 + 18 * 2 + 2
    assert "тайная правка" not in caplog.text and "816 из 900" not in caplog.text
    assert "24/24" in caplog.text and "ETA" in caplog.text
    data = json.loads((target / "checkpoint.json").read_text())
    assert len(data["steps"]) == 24 and len(data["order"]) == 24
    assert data["progress"] == {"completed": 24, "invalid": 0, "eta_s": 0}
    assert data["config"]["baseline"] == BASE
    report = (target / "report.md").read_text()
    assert "24/24" in report and "68.0" in report and "тайная правка" not in report
    assert "18 знакомых" in report and "6 новых" in report
    assert "2/2" in report and "4/4" in report
    assert "Решение изменилось" in report
    assert "story-21" in report and "story-20" in report
    assert "24.0 мин" in report and "62.0 мин" in report
    blind = (target / "blind.html").read_text()
    assert blind.count("<article>") == 48 and "тайная правка" not in blind
    audit = (target / "audit.html").read_text()
    assert "&lt;script&gt;тайная правка" in audit and "816 из 900" in audit
    assert "Черновик" in audit and "Повторная проверка" in audit
    assert "<img src=x>" not in audit + blind
    pi.clear()
    assert compare(tmp_path) == 0 and not pi
    assert blind == (target / "blind.html").read_text()


def test_interrupted_check_resumes_from_last_request_even_without_original_folder(
    tmp_path: Path, pi: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    old = baseline(tmp_path)
    generate = engine.generate

    def interrupt(task: Task) -> Answer:
        if task.key == "check-01":
            raise RuntimeError("interrupted")
        return generate(task)

    with monkeypatch.context() as patch:
        patch.setattr(engine, "generate", interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            compare(tmp_path)
    assert pi == ["facts-01", "draft-01"]
    state = json.loads((tmp_path / NAME / "checkpoint.json").read_text())
    assert state["progress"]["completed"] == 0 and state["progress"]["eta_s"] > 0
    old.parent.rename(tmp_path / "moved")
    assert compare(tmp_path) == 0
    assert pi[2] == "check-01" and pi.count("facts-01") == 1
    with pytest.raises(ValueError, match="incompatible"):
        compare(tmp_path, source=None)


@pytest.mark.parametrize("damage", ["missing", "incomplete", "invalid", "changed", "symlink"])
def test_baseline_must_be_explicit_valid_complete_and_unchanged(
    tmp_path: Path, pi: list[str], damage: str
) -> None:
    if damage != "missing":
        old = baseline(tmp_path)
        data = json.loads(old.read_text())
        if damage == "incomplete":
            del data["answers"][QWEN]["story-18"]
        elif damage == "invalid":
            data["answers"][QWEN]["story-02"].update(output=None, error="token_limit")
        elif damage == "changed":
            data["config"]["workload"] = "unknown"
        old.write_text(json.dumps(data))
        if damage == "symlink":
            original = old.rename(tmp_path / "real")
            old.symlink_to(original)
    with pytest.raises(ValueError, match="[Bb]aseline"):
        compare(tmp_path)
    assert not pi and not (tmp_path / NAME / "checkpoint.json").is_file()


def test_fresh_comparison_does_not_need_writing_and_counts_failed_json_separately(
    tmp_path: Path, pi: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    generate = engine.generate

    def failure(task: Task) -> Answer:
        if task.key == "check-01":
            return Answer(90, 100, 30, 80000, 10000, None, "invalid_json")
        return generate(task)

    monkeypatch.setattr(engine, "generate", failure)
    assert compare(tmp_path, source=None) == 1
    assert len([key for key in pi if key.startswith("story-")]) == 24
    assert "edit-01" not in pi
    target = tmp_path / NAME
    assert "invalid_json" in (target / "report.md").read_text()
    assert "Ответ не прошёл" in (target / "blind.html").read_text()
    assert json.loads((target / "checkpoint.json").read_text())["progress"]["invalid"] == 1


@pytest.mark.parametrize("damage", ["hole", "bad_id", "order", "budget", "partial_copy", "nan"])
def test_resume_checks_sequence_and_evidence_before_inference(
    tmp_path: Path, pi: list[str], damage: str
) -> None:
    baseline(tmp_path)
    assert compare(tmp_path, "probe") == 0
    path = tmp_path / NAME / "checkpoint.json"
    data = json.loads(path.read_text())
    if damage == "hole":
        del data["steps"]["story-01"]["check"]
    elif damage == "bad_id":
        data["steps"]["story-01"]["draft"]["output"]["used"] = ["Z"]
    elif damage == "order":
        data["order"]["story-01"] = ["direct", "direct"]
    elif damage == "budget":
        data["config"]["ubatch"] = 256
    elif damage == "partial_copy":
        del data["steps"]["story-11"]["direct"]
    else:
        data["steps"]["story-01"]["facts"]["seconds"] = float("nan")
    path.write_text(json.dumps(data))
    pi.clear()
    with pytest.raises(ValueError, match="incompatible"):
        compare(tmp_path)
    assert not pi


def test_suite_limits_and_isolation(tmp_path: Path, pi: list[str]) -> None:
    from local_llm.__main__ import main

    for args in (
        ["--baseline", BASE],
        ["--suite", "editorial", "--baseline", "../x"],
        ["--suite", "editorial", "--name", BASE],
        ["--suite", "editorial", "--threads", "4"],
        ["--suite", "editorial", "--model", "ruadapt4"],
        ["--suite", "editorial", "--context", "4096"],
    ):
        with pytest.raises(SystemExit) as exc:
            main(["run", *args], results=tmp_path, weights=tmp_path)
        assert exc.value.code == 2
    assert not pi
    assert main(["probe", "--suite", "editorial"], results=tmp_path, weights=tmp_path) == 0
    assert (tmp_path / NAME / "checkpoint.json").is_file()
    assert pi.count("story-01") == pi.count("story-04") == 1


@pytest.mark.parametrize("missing", ["audit.html", "review.html"])
def test_missing_reports_fail_before_loading_model(
    tmp_path: Path, pi: list[str], monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    original = Path.read_text

    def read(path: Path, *args: Any, **kwargs: Any) -> str:
        if path.name == missing:
            raise FileNotFoundError(missing)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    with pytest.raises(ValueError, match="template"):
        compare(tmp_path, source=None)
    assert not pi


def test_blind_comparison_does_not_expose_method_until_reveal(
    tmp_path: Path, pi: list[str]
) -> None:
    from playwright.sync_api import sync_playwright

    compare(tmp_path, source=None)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 375, "height": 780})
            page.goto((tmp_path / NAME / "blind.html").as_uri())
            assert page.locator("section:visible").count() == 18
            assert page.locator("select:visible").count() == 36
            assert not page.locator(".identity:visible").count()
            assert "18 знакомых" in page.locator("#guide").inner_text()
            page.locator("select").first.select_option("edit")
            page.reload()
            assert page.locator("select").first.input_value() == "edit"
            page.locator("#next").click()
            assert page.locator("section:visible").count() == 6
            assert page.locator("select:visible").count() == 12
            page.get_by_text("Раскрыть методы").click()
            assert "Один запрос" in page.locator("#score").inner_text()
            page.locator("#next").click()
            assert "правка 1" in page.locator("#score").inner_text()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.goto((tmp_path / NAME / "audit.html").as_uri())
            assert not page.locator("img").count()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            browser.close()
