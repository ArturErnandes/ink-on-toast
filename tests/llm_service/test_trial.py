"""Exercise real checkpoints and reports. Replace only the expensive inference boundary."""

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest


@pytest.fixture
def fake_pi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    from local_llm import engine, trial
    from local_llm.cases import Task
    from local_llm.engine import Answer
    from local_llm.models import Model

    calls: list[str] = []

    def verify(directory: Path, model: Model) -> Path:
        return directory / model.filename

    @contextmanager
    def server(
        weights: Path, threads: int, context: int, *, guard: object | None = None
    ) -> Iterator[int]:
        if weights.name.endswith("Q3_K_S.gguf"):
            assert guard is not None
        yield 123

    def generate(task: Task) -> Answer:
        calls.append(task.key)
        if task.cards:
            return Answer(20, 200, 10, 18000, 2000, {"keep": []}, None)
        note = {
            "action": "write",
            "title": "Закрытый текст",
            "body": "<img src=x> Сюжет & факты",
            "sources": [1],
        }
        if task.story and task.story.defer:
            note = {"action": "skip", "title": "", "body": "", "sources": []}
        return Answer(60, 300, 120, 30000, 30000, note, None)

    monkeypatch.setattr(trial, "verify", verify)
    monkeypatch.setattr(engine, "server", server)
    monkeypatch.setattr(engine, "generate", generate)
    return calls


def test_writing_probe_and_run_produce_54_answers_and_preserve_classic_series(
    tmp_path: Path, fake_pi: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    from local_llm.trial import run

    caplog.set_level(logging.INFO)
    old = tmp_path / "room-23"
    new = tmp_path / "writing"
    run("probe", tmp_path, old)
    original = (old / "checkpoint.json").read_bytes()
    fake_pi.clear()
    with pytest.raises(ValueError, match="incompatible"):
        run("run", tmp_path, old, suite="writing")
    assert (old / "checkpoint.json").read_bytes() == original
    assert run("probe", tmp_path, new, suite="writing") == 0
    assert fake_pi == ["story-01", "story-04"] * 3
    assert not (new / "blind.html").exists()
    assert run("run", tmp_path, new, suite="writing") == 0
    assert len(fake_pi) == 54 and all(key.startswith("story-") for key in fake_pi)
    checkpoint = json.loads((new / "checkpoint.json").read_text())
    assert list(checkpoint["answers"]) == ["qwen35", "ruadapt4", "qwen35_4b"]
    assert all(len(batch) == 18 for batch in checkpoint["answers"].values())
    assert "Закрытый текст" not in caplog.text
    assert "18/18" in caplog.text and "ETA" in caplog.text
    report = (new / "report.md").read_text()
    assert "## Отбор" not in report and "200 карточек" not in report
    assert "Q3_K_S" in report and "Q4_K_M" in report and "18/18" in report
    assert "2/2" in report and "vikhr" not in report and "Закрытый текст" not in report
    html = (new / "blind.html").read_text()
    assert html.count("<article>") == 54 and "<img src=x>" not in html
    assert "Ruadapt" in html and "Qwen3.5-4B" in html and "Qwen3.5-2B" in html
    run("run", tmp_path, new, suite="writing")
    assert len(fake_pi) == 54 and (new / "blind.html").read_text() == html
    with pytest.raises(ValueError, match="incompatible"):
        run("run", tmp_path, new)


def test_writing_review_separates_unseen_pairs_and_hides_authors_until_reveal(
    tmp_path: Path, fake_pi: list[str]
) -> None:
    from playwright.sync_api import sync_playwright

    from local_llm.trial import run

    run("run", tmp_path, tmp_path, suite="writing")
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 375, "height": 780})
            page.goto((tmp_path / "blind.html").as_uri())
            assert page.locator("section:visible").count() == 12
            assert page.locator("select:visible").count() == 36
            assert not page.locator(".identity:visible").count()
            assert page.locator("#reveal").is_disabled()
            page.locator("select").first.select_option("edit")
            page.reload()
            assert page.locator("select").first.input_value() == "edit"
            page.locator("#next").click()
            assert page.locator("section:visible").count() == 6
            assert page.locator("select:visible").count() == 18
            assert not page.locator(".identity:visible").count()
            page.locator("#reveal").click()
            assert page.locator(".identity:visible").count() == 18
            assert "Ruadapt" in page.locator("#score").inner_text()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            browser.close()


def test_probe_is_reused_and_blind_copy_escapes_model_markup(
    tmp_path: Path, fake_pi: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    from local_llm.trial import run

    caplog.set_level(logging.INFO)
    folder = tmp_path / "out"
    run("probe", tmp_path, folder)
    assert len(fake_pi) == 6
    assert not (folder / "blind.html").exists()
    assert "Закрытый текст" not in caplog.text and "816 из 900" not in caplog.text
    assert "qwen25" in caplog.text and "ETA" in caplog.text
    run("run", tmp_path, folder)
    assert len(fake_pi) == 3 * 37
    assert fake_pi.count("story-01") == 3
    assert "Закрытый текст" not in caplog.text
    html = (folder / "blind.html").read_text()
    assert html.count("Закрытый текст") == 30 and "<img src=x>" not in html
    assert "&lt;img src=x&gt;" in html
    assert "816 из 900" in html
    summary = (folder / "report.md").read_text()
    assert "Закрытый текст" not in summary and "2048" in summary
    assert "qwen25" in summary and "vikhr" in summary and "qwen35" in summary
    run("run", tmp_path, folder)
    assert len(fake_pi) == 111 and (folder / "blind.html").read_text() == html


def test_stop_retry_and_incompatible_resume_are_distinct(
    tmp_path: Path, fake_pi: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from local_llm import engine, trial
    from local_llm.cases import Task
    from local_llm.engine import Answer

    folder = tmp_path / "out"
    generate = engine.generate

    def interrupt(task: Task) -> Answer:
        if task.story:
            raise RuntimeError("engine unavailable")
        return generate(task)

    with monkeypatch.context() as patch:
        patch.setattr(engine, "generate", interrupt)
        with pytest.raises(RuntimeError, match="unavailable"):
            trial.run("probe", tmp_path, folder)
    assert fake_pi == ["rank-01"]
    trial.run("probe", tmp_path, folder)
    assert len(fake_pi) == 6 and fake_pi.count("rank-01") == 3
    before = (folder / "checkpoint.json").read_bytes()
    with pytest.raises(ValueError, match="incompatible"):
        trial.run("run", tmp_path, folder, threads=4)
    assert before == (folder / "checkpoint.json").read_bytes()


def test_classic_probe_from_before_the_watchdog_resumes_only_with_matching_settings(
    tmp_path: Path, fake_pi: list[str]
) -> None:
    from local_llm.trial import run

    run("probe", tmp_path, tmp_path)
    path = tmp_path / "checkpoint.json"
    saved = json.loads(path.read_text())
    # The first real Pi run used the unguarded server in 43af6db.
    saved["config"]["workload"] = "02465cfa09bb35b6698fe3c34d730f975e95a594b080a8e2b85bc17a60dc1f48"
    path.write_text(json.dumps(saved))
    assert run("probe", tmp_path, tmp_path) == 0
    assert len(fake_pi) == 6
    saved["config"]["workload"] = "b" * 64
    path.write_text(json.dumps(saved))
    with pytest.raises(ValueError, match="incompatible"):
        run("probe", tmp_path, tmp_path)


def test_failed_guard_cannot_skip_the_interrupted_story_or_erase_work(
    tmp_path: Path, fake_pi: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from local_llm import engine, trial
    from local_llm.cases import Task
    from local_llm.engine import Answer

    generate = engine.generate

    def interrupted(task: Task) -> Answer:
        if len(fake_pi) == 20:
            raise RuntimeError("memory guard")
        return generate(task)

    with monkeypatch.context() as patch:
        patch.setattr(engine, "generate", interrupted)
        with pytest.raises(RuntimeError, match="memory guard"):
            trial.run("run", tmp_path, tmp_path, suite="writing")
    assert not (tmp_path / "blind.html").exists()
    assert trial.run("run", tmp_path, tmp_path, suite="writing") == 0
    assert len(fake_pi) == 54
    assert fake_pi[20] == "story-03"


def test_pre_fix_writing_checkpoint_resumes_at_story_two_without_reordering(
    tmp_path: Path, fake_pi: list[str]
) -> None:
    from local_llm.trial import run

    run("run", tmp_path, tmp_path, suite="writing")
    path = tmp_path / "checkpoint.json"
    saved = json.loads(path.read_text())
    # The exact writing workload from 40e0330, before the memory cap adjustment.
    original = "2387f9a7592b1dbdde77ce2fe16ea23be9d5fc73e52781e7bc8c5aadb7d85d3f"
    saved["config"]["workload"] = original
    last = saved["answers"]["qwen35_4b"]
    saved["answers"]["qwen35_4b"] = {"story-01": last["story-01"]}
    (tmp_path / "blind.html").unlink()
    fake_pi.clear()
    for name, value in (("workload", "0" * 64), ("ubatch", 64)):
        broken = dict(saved, config={**saved["config"], name: value})
        path.write_text(json.dumps(broken))
        with pytest.raises(ValueError, match="incompatible"):
            run("run", tmp_path, tmp_path, suite="writing")
        assert json.loads(path.read_text()) == broken
    assert not fake_pi
    path.write_text(json.dumps(saved))
    assert run("run", tmp_path, tmp_path, suite="writing") == 0
    assert fake_pi == [f"story-{i:02}" for i in range(2, 19)]
    resumed = json.loads(path.read_text())
    assert resumed["order"] == saved["order"]
    for model, answers in saved["answers"].items():
        for story, old in answers.items():
            assert resumed["answers"][model][story] == old
    assert (tmp_path / "blind.html").read_text().count("<article>") == 54


def test_failed_answer_is_visible_without_counting_it_as_an_editorial_skip(
    tmp_path: Path, fake_pi: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from local_llm import engine, trial
    from local_llm.cases import Task
    from local_llm.engine import Answer

    folder = tmp_path / "out"
    generate = engine.generate

    def truncate(task: Task) -> Answer:
        if task.key == "story-04":
            return Answer(60, 300, 256, 30000, 30000, None, "token_limit")
        return generate(task)

    monkeypatch.setattr(engine, "generate", truncate)
    failures = trial.run("run", tmp_path, folder)
    data = json.loads((folder / "checkpoint.json").read_text())
    assert failures == 3
    assert data["answers"]["vikhr"]["story-04"]["error"] == "token_limit"
    summary = (folder / "report.md").read_text()
    assert "token_limit" in summary and "1/2" in summary


def test_damaged_checkpoint_cannot_silently_restart(tmp_path: Path, fake_pi: list[str]) -> None:
    from local_llm.trial import run

    file = tmp_path / "checkpoint.json"
    file.write_text("{")
    with pytest.raises(ValueError):
        run("run", tmp_path, tmp_path)
    assert not fake_pi and file.read_text() == "{"


def test_probe_eta_scales_the_two_tasks_separately() -> None:
    from local_llm.engine import Answer
    from local_llm.report import remaining

    a = Answer(20, 200, 10, 18000, 2000, {"keep": []}, None)
    b = Answer(60, 300, 120, 30000, 30000, None, "token_limit")
    assert remaining({}) is None
    assert remaining({"rank-01": a}) is None
    assert remaining({"rank-01": a, "story-01": b}) == 1140  # 24 groups and 11 stories


def test_lock_is_exclusive_and_released_after_failure(tmp_path: Path) -> None:
    from local_llm.trial import exclusive

    with exclusive(tmp_path), pytest.raises(RuntimeError, match="already"):
        with exclusive(tmp_path):
            pytest.fail("Two inference tasks must not share the Pi")
    with exclusive(tmp_path):
        pass


def test_review_reveals_results_on_demand_and_persists_votes(
    tmp_path: Path, fake_pi: list[str]
) -> None:
    from playwright.sync_api import sync_playwright

    from local_llm.trial import run

    run("run", tmp_path, tmp_path)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 360, "height": 750})
            page.goto((tmp_path / "blind.html").as_uri())
            assert not page.locator(".identity:visible").count()
            assert page.locator("select").count() == 36
            assert not page.locator("img").count()
            page.locator("select").first.select_option("ready")
            page.reload()
            assert page.locator("select").first.input_value() == "ready"
            page.get_by_role("button", name="Раскрыть модели").click()
            assert page.locator(".identity:visible").count() == 36
            assert "готово 1" in page.locator("#score").inner_text()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            browser.close()
