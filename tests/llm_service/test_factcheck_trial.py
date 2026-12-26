"""Checkpoint and reporting contract for a fourth, completely offline, comparison."""

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from local_llm import editorial, engine, trial
from local_llm.cases import Task
from local_llm.comparison import Comparison
from local_llm.engine import Answer
from local_llm.guard import MemoryGuard
from local_llm.models import Model

BASE = "editorial-01"
NAME = "factcheck-01"
COPY = {"title": "Обновление", "body": "Вышло обновление. Сроки известны.", "used": ["A"]}
BAD = Answer(60, 100, 30, 40000, 20000, None, "bad_review")


def answer(**data: Any) -> Answer:
    return Answer(60, 100, 30, 40000, 20000, data, None)


def previous(root: Path) -> Path:
    old = root / BASE
    old.mkdir()
    state = Comparison.open(old, None)
    state.config["baseline"] = "writing-01"
    assert state.config["workload"] == (
        "7d861e6cd247945e5255c70be33a7f62811885460f5b0f867925e62987d935e2"
    )
    for n, task in enumerate(editorial.TASKS, 1):
        batch = state.steps[task.key]
        batch["direct"] = answer(**editorial.SKIP)
        batch["facts"] = answer(facts=["A"])
        batch["draft"] = answer(**COPY)
        if n == 1:
            batch["check"] = answer(verdict="revise", note="<script>Секрет</script>")
            batch["edit"] = answer(**{**COPY, "title": "Текст старой правки"})
            batch["recheck"] = BAD
        elif n in (2, 3, 4):
            batch["check"] = BAD
        else:
            batch["check"] = answer(verdict="reject", note="Сомнения")
    state.save(old)
    return old / "checkpoint.json"


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    keys: list[str] = []

    def verify(path: Path, model: Model) -> Path:
        assert model.key == "qwen35_4b"
        return path / model.filename

    @contextmanager
    def server(path: Path, threads: int, context: int, *, guard: MemoryGuard) -> Iterator[int]:
        assert (threads, context) == (3, 2048)
        assert isinstance(guard, MemoryGuard)
        yield 123

    def generate(task: Task) -> Answer:
        phase, n = task.key.split("-")
        keys.append(task.key)
        assert "Секрет" not in task.prompt and "Текст старой правки" not in task.prompt
        value: dict[str, Any]
        if phase == "facts":
            value = {"facts": [] if n == "28" else ["A"]}
        elif phase in ("draft", "repair"):
            value = COPY
        elif phase == "check":
            value = {"verdict": "accept", "note": ""}
        else:
            assert phase in ("verify", "confirm")
            issue = "scope" if n == "03" or (n == "01" and phase == "verify") else "ok"
            good = {"issue": "ok", "refs": ["A"]}
            value = {
                "event": "rumor"
                if n in {"04", "11", "14", "18", "20", "24", "31"}
                else "confirmed",
                "basis": "A",
                "title": {**good, "issue": issue},
                "s1": good,
                "s2": good,
            }
        return answer(**task.checked(value))

    monkeypatch.setattr(trial, "verify", verify)
    monkeypatch.setattr(engine, "server", server)
    monkeypatch.setattr(engine, "generate", generate)
    return keys


def run(root: Path, stage: str = "run") -> int:
    return trial.run(stage, root, root / NAME, suite="factcheck", baseline=BASE)


def test_probe_resume_separates_historical_errors_and_counts_shared_work_once(
    tmp_path: Path, calls: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    old = previous(tmp_path)
    before = old.read_bytes()
    folder = tmp_path / NAME
    assert run(tmp_path, "probe") == 0
    assert calls == ["verify-01", "repair-01", "confirm-01", "verify-04"]
    assert old.read_bytes() == before
    assert not (folder / "blind.html").exists()
    assert "2/2" in (folder / "report.md").read_text()
    old.parent.rename(tmp_path / "moved")
    calls.clear()
    assert run(tmp_path) == 0
    assert len(calls) == 24 + 4 + 7 * 4 + 1 - 4
    assert [k for k in calls if k.endswith("-25")] == [
        "facts-25",
        "draft-25",
        "check-25",
        "verify-25",
    ]
    assert [k for k in calls if k.endswith("-28")] == ["facts-28"]
    assert "Секрет" not in caplog.text and "Обновление" not in caplog.text
    assert "32/32" in caplog.text and "ETA" in caplog.text
    data = json.loads((folder / "checkpoint.json").read_text())
    assert data["config"]["ubatch"] == 128
    assert data["config"]["suite"] == "factcheck"
    assert data["config"]["baseline"] == BASE
    assert data["progress"] == {"completed": 32, "invalid": 0, "eta_s": 0}
    assert not any("direct" in b for b in data["steps"].values())
    assert data["steps"]["story-01"]["recheck"]["error"] == "bad_review"
    state = Comparison.open(folder, BASE, suite="factcheck")
    assert state.finished()["story-01"].status == "edited"
    assert state.finished()["story-03"].status == "held"
    assert state.finished()["story-04"].status == "rejected"
    assert state.finished()["story-28"].status == "skipped"
    calls.clear()
    assert run(tmp_path) == 0 and not calls
    assert json.loads((folder / "checkpoint.json").read_text())["order"] == data["order"]


def test_resume_only_pending_confirm_and_count_new_failures(
    tmp_path: Path, calls: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    previous(tmp_path)
    generate = engine.generate

    def fail(task: Task) -> Answer:
        if task.key == "confirm-01":
            raise RuntimeError("lost session")
        return generate(task)

    monkeypatch.setattr(engine, "generate", fail)
    with pytest.raises(RuntimeError, match="lost session"):
        run(tmp_path)
    assert calls == ["verify-01", "repair-01"]
    file = tmp_path / NAME / "checkpoint.json"
    partial = json.loads(file.read_text())
    assert partial["progress"]["completed"] == 0
    assert partial["progress"]["eta_s"] > 0

    def broken(task: Task) -> Answer:
        return BAD if task.key == "verify-02" else generate(task)

    monkeypatch.setattr(engine, "generate", broken)
    assert run(tmp_path) == 1
    assert calls[2] == "confirm-01"
    assert json.loads(file.read_text())["progress"]["invalid"] == 1
    assert run(tmp_path) == 1


@pytest.mark.parametrize("damage", ["absent", "symlink", "model", "gap", "missing", "draft"])
def test_can_only_start_with_a_complete_compatible_control(
    tmp_path: Path, calls: list[str], damage: str
) -> None:
    if damage != "absent":
        original = previous(tmp_path)
        data = json.loads(original.read_text())
        if damage == "model":
            data["config"]["workload"] = "different"
        elif damage == "gap":
            del data["steps"]["story-01"]["check"]
        elif damage == "missing":
            del data["steps"]["story-01"]["recheck"]
        elif damage == "draft":
            data["steps"]["story-02"]["draft"]["output"]["used"] = ["Z"]
        original.write_text(json.dumps(data))
        if damage == "symlink":
            original.symlink_to(original.rename(original.with_suffix(".saved")))
    with pytest.raises(ValueError, match="editorial"):
        run(tmp_path)
    assert not calls and not (tmp_path / NAME / "checkpoint.json").exists()


def test_resume_refuses_incomplete_controls_or_forged_new_verdict(
    tmp_path: Path, calls: list[str]
) -> None:
    previous(tmp_path)
    assert run(tmp_path, "probe") == 0
    file = tmp_path / NAME / "checkpoint.json"
    raw = file.read_text()
    calls.clear()
    for damage in ("old", "new", "order"):
        data = json.loads(raw)
        if damage == "old":
            del data["steps"]["story-19"]["check"]
        elif damage == "new":
            data["steps"]["story-01"]["verify"]["output"]["title"]["refs"] = ["X"]
        else:
            data["order"]["story-01"] = ["direct", "reviewed"]
        file.write_text(json.dumps(data))
        with pytest.raises(ValueError, match="incompatible"):
            run(tmp_path)
    assert not calls


def test_factcheck_cli_rejects_invalid_settings(tmp_path: Path, calls: list[str]) -> None:
    from local_llm.__main__ import main

    for args in (
        ["--suite", "factcheck"],
        ["--suite", "factcheck", "--baseline", "writing-01"],
        ["--suite", "factcheck", "--baseline", BASE, "--name", BASE],
        ["--suite", "factcheck", "--baseline", BASE, "--context", "4096"],
        ["--suite", "factcheck", "--baseline", BASE, "--threads", "4"],
        ["--suite", "factcheck", "--baseline", BASE, "--model", "ruadapt4"],
        ["--suite", "editorial", "--name", NAME],
        ["--suite", "writing", "--name", NAME],
    ):
        with pytest.raises(SystemExit):
            main(["probe", *args], results=tmp_path, weights=tmp_path)
    assert not calls and not (tmp_path / NAME).exists()
    previous(tmp_path)
    assert (
        main(
            ["probe", "--suite", "factcheck", "--baseline", BASE],
            results=tmp_path,
            weights=tmp_path,
        )
        == 0
    )
    assert (tmp_path / NAME / "checkpoint.json").is_file()


def test_read_only_preflight_validates_source_without_creating_a_new_series(
    tmp_path: Path, calls: list[str]
) -> None:
    from local_llm.comparison import check_control

    old = previous(tmp_path)
    before = old.read_bytes()
    assert check_control(tmp_path, BASE) == (24, 4)
    for source in ("../editorial-01", "writing-01", "editorial-02", "editorial-01/../editorial-01"):
        with pytest.raises(ValueError):
            check_control(tmp_path, source)
    assert not calls and not (tmp_path / NAME).exists()
    assert old.read_bytes() == before


def test_reports_keep_eight_unseen_pairs_separate_and_hide_methods_until_reveal(
    tmp_path: Path, calls: list[str]
) -> None:
    from playwright.sync_api import sync_playwright

    previous(tmp_path)
    assert run(tmp_path) == 0
    folder = tmp_path / NAME
    report = (folder / "report.md").read_text()
    assert "32/32" in report and "57.0 мин" in report and "Секрет" not in report
    assert "24 знакомых" in report and "8 новых" in report
    assert "17/18" in report and "6/6" in report and "8 из 18" in report
    assert "Ошибок формата в сохранённой проверке · 4" in report
    assert "Ошибок формата в новых запросах · 0" in report
    assert report.count("bad_review") == 4
    audit = (folder / "audit.html").read_text()
    assert "Сверка по фразам" in audit and "Точечная правка" in audit
    assert "Отложено" in audit and "ошибка" in audit.lower()
    assert "<script>Секрет" not in audit and "&lt;script&gt;Секрет" in audit
    assert "заголовок" in audit and "Пропущено условие" in audit
    blind = (folder / "blind.html").read_text()
    assert "Секрет" not in blind and "Текст старой правки" not in blind
    assert "@@" not in blind and "шести новым" not in blind
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 375, "height": 780})
            page.goto((folder / "blind.html").as_uri())
            assert page.locator("section:visible").count() == 24
            assert page.locator("article:visible").count() == 48
            assert not page.locator(".identity:visible").count()
            assert page.locator("#reveal").is_disabled()
            # Marking every *skip* and error "ready" must never count towards quality.
            page.evaluate("""() => {
                for (const f of document.querySelectorAll('select')) f.value='ready';
                document.querySelector('select').dispatchEvent(new Event('change'));
            }""")
            page.locator("#next").click()
            assert page.locator("section:visible").count() == 8
            page.locator("#reveal").click()
            assert "6/6" in page.locator("#score").inner_text()
            page.locator("#next").click()
            score = page.locator("#score").inner_text()
            assert "17/18" in score and "0/18" in score
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.reload()
            assert page.locator("select").first.input_value() == "ready"
            assert not page.locator(".identity:visible").count()
            page.goto((folder / "audit.html").as_uri())
            assert page.locator("section").count() == 32
            page.locator("summary").first.click()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            browser.close()
