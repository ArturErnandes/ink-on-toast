"""An independent writing series must never assemble or score headline batches."""

import logging
from collections import Counter
from pathlib import Path

import pytest


def test_writing_inputs_keep_answers_and_editor_notes_private() -> None:
    from local_llm import writing
    from local_llm.cases import STORIES

    tasks = writing.TASKS
    assert len(tasks) == len({task.key for task in tasks}) == 18
    assert [t.story for t in tasks[:12]] == list(STORIES)
    new = [t.story for t in tasks[12:] if t.story]
    assert Counter(s.languages for s in new) == {"ru/ru": 2, "ru/en": 2, "en/en": 2}
    assert sum(s.defer for s in new) == 2
    for task in tasks:
        assert task.story and not task.cards
        assert task.story.first in task.prompt and task.story.second in task.prompt
        assert task.story.check not in task.prompt
        assert task.max_tokens == 256
        # A partial skip must not hide generated copy from an editor.
        with pytest.raises(ValueError, match="bad_skip"):
            task.checked({"action": "skip", "title": "", "body": "Утечка", "sources": []})


def test_writing_catalogue_reuses_only_the_control_and_resumes_partial_files(
    tmp_path: Path,
) -> None:
    from local_llm import models

    models_to_get = models.catalogue("writing")
    assert [m.key for m in models_to_get] == ["qwen35", "ruadapt4", "qwen35_4b"]
    assert models_to_get[0] == models.MODELS[2]
    (tmp_path / models.MODELS[2].filename).touch()
    assert sum(models.bytes_needed(tmp_path, m) for m in models_to_get) == 3_982_015_776
    for m in models_to_get[1:]:
        assert len(m.revision) == 40 and len(bytes.fromhex(m.digest)) == 32
        assert m.url.endswith("Q3_K_S.gguf")
    with pytest.raises(ValueError):
        models.catalogue("typo")


def test_missing_writing_control_never_falls_back_to_other_weights(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from local_llm.__main__ import main

    caplog.set_level(logging.INFO)
    assert main(["run", "--suite", "writing"], results=tmp_path, weights=tmp_path) == 1
    assert (tmp_path / "writing-t3-c2048").is_dir()
    log = (tmp_path / "progress.log").read_text()
    assert "Qwen3.5-2B" in log and "qwen25" not in log


def test_citation_audit_catches_the_first_trials_specific_errors() -> None:
    from local_llm import writing

    latency = {"action": "write", "title": "Люмен", "body": "С 800 до 400 мс.", "sources": [1]}
    assert "source_2" in writing.flags("story-05", latency)
    assert not writing.flags("story-05", dict(latency, sources=[2]))
    assert "source_2" in writing.flags("story-08", dict(latency, body="Начали две школы."))
    assert "marker" in writing.flags("story-08", dict(latency, body="Private-Neon"))
    assert "units" in writing.flags("story-01", dict(latency, body="Собрали 816 документов."))
    assert "name" in writing.flags("story-02", dict(latency, title="Льготы в Таллинне"))
    assert "metric" in writing.flags("story-05", dict(latency, body="Средняя задержка 400 мс."))
    assert not writing.flags("story-01", dict(latency, body="Разместили 816 фрагментов."))
    assert not writing.flags("story-04", {"action": "skip"})


def test_writing_estimates_do_not_bill_unrequested_headlines() -> None:
    from local_llm.engine import Answer
    from local_llm.report import remaining

    first = Answer(60, 300, 120, 30000, 30000, None, "token_limit")
    assert remaining({}, suite="writing") is None
    assert remaining({"story-01": first}, suite="writing") == 17 * 60


def test_writing_cli_rejects_out_of_suite_models_and_larger_context(tmp_path: Path) -> None:
    from local_llm.__main__ import main

    for options in (
        ["--suite", "writing", "--model", "vikhr"],
        ["--suite", "writing", "--context", "4096"],
        ["--model", "ruadapt4"],
    ):
        with pytest.raises(SystemExit) as error:
            main(["run", *options], weights=tmp_path, results=tmp_path)
        assert error.value.code == 2
    assert not list(tmp_path.iterdir())
