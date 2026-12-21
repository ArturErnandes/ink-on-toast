"""The original sources, never the editorial key, drive all generation steps."""

from typing import Any

import pytest

from local_llm import engine, models, writing
from local_llm.cases import Story, Task
from local_llm.engine import Answer

ARTICLE: dict[str, Any] = {
    "title": "В городе Таль подешевел проездной",
    "body": "С 5 марта проездной стоит 840 рублей вместо 900. Разовый билет стоит 42 рубля.",
    "used": ["A", "D"],
}
PASS = {"verdict": "accept", "note": ""}
FIX = {"verdict": "revise", "note": "Сверить цену разового билета."}
FAIL = {"verdict": "reject", "note": "Нет подтверждения."}


def answer(**value: Any) -> Answer:
    return Answer(100.0, 248, 64, 80000, 20000, value, None)


def test_control_keeps_all_writing_prompts_and_adds_six_unseen_pairs() -> None:
    assert "editorial" in models.SUITES
    from local_llm import editorial

    assert models.catalogue("editorial") == (models.WRITERS[2],)
    assert editorial.TASKS[:18] == writing.TASKS
    assert len({t.key for t in editorial.TASKS}) == 24
    assert sum(bool(t.story and t.story.defer) for t in editorial.TASKS[18:]) == 2
    for task in editorial.TASKS:
        assert task.story and task.story.check not in task.prompt
        assert task.prompt.startswith(writing.PROMPT)
        request = editorial.advance(task, {})
        assert isinstance(request, Task)
        assert task.story.check not in request.prompt
        assert request.story is None
        assert request.key == task.key.replace("story", "facts")


def test_only_verbatim_evidence_is_passed_to_the_writer_then_checked_against_both() -> None:
    from local_llm import editorial

    task = writing.TASKS[1]
    facts = editorial.advance(task, {})
    assert isinstance(facts, Task)
    assert facts.checked({"facts": ["A", "D"]}) == {"facts": ["A", "D"]}
    for bad in (["E"], ["A", "A"], [True], [1], ["A", "wrong"], "A", None):
        with pytest.raises(ValueError):
            facts.checked({"facts": bad})
    steps = {"facts": answer(facts=["A", "D"])}
    draft = editorial.advance(task, steps)
    assert isinstance(draft, Task)
    assert "840 рублей вместо 900" in draft.prompt and "42 рубля" in draft.prompt
    assert "26 февраля" not in draft.prompt
    assert "вердикт" not in draft.prompt
    assert draft.checked(ARTICLE) == ARTICLE
    with pytest.raises(ValueError):
        draft.checked(dict(ARTICLE, used=["C"]))
    steps["draft"] = answer(**ARTICLE)
    checker = editorial.advance(task, steps)
    assert isinstance(checker, Task)
    assert "26 февраля" in checker.prompt and ARTICLE["title"] in checker.prompt
    assert "Снижение на 60" not in checker.prompt
    assert checker.checked(PASS) == PASS
    steps["check"] = answer(**PASS)
    result = editorial.advance(task, steps)
    assert isinstance(result, editorial.Outcome) and result.status == "accepted"
    assert result.output and result.output["sources"] == [1, 2]


def test_empty_selection_refuses_and_bad_json_is_never_a_correct_refusal() -> None:
    from local_llm import editorial

    story = writing.TASKS[3]
    empty = editorial.advance(story, {"facts": answer(facts=[])})
    assert isinstance(empty, editorial.Outcome) and empty.status == "skipped"
    assert empty.output == {"action": "skip", "title": "", "body": "", "sources": []}
    bad = Answer(1, 2, 3, 4, 5, None, "invalid_json")
    failure = editorial.advance(story, {"facts": bad})
    assert isinstance(failure, editorial.Outcome)
    assert failure.status == "invalid" and failure.output is None


def test_translated_numerals_and_typographic_spacing_keep_their_evidence() -> None:
    from local_llm import editorial

    text = {
        "title": "Планшеты дошли до 2 школ",
        "body": "В 2 школах начались испытания. Ещё 10 ждут поставки.",
        "used": ["B", "C"],
    }
    assert not editorial.problems(text, editorial.evidence(writing.TASKS[7]))
    text.update(
        title="Снижение на 25\u00a0%",
        body="Было 4 %, стало 3 %. Период наблюдения — неделя.",
        used=["A", "B", "C"],
    )
    assert not editorial.problems(text, editorial.evidence(writing.TASKS[8]))


def test_label_does_not_get_separated_from_its_claim() -> None:
    from local_llm import editorial

    for task in editorial.TASKS:
        assert task.story
        quotes = editorial.evidence(task)
        for n, material in enumerate((task.story.first, task.story.second), 1):
            assert " ".join(line for source, line in quotes.values() if n == source) == material
    assert editorial.evidence(writing.TASKS[1])["A"][1].startswith("Город «Таль». С 5 марта")


@pytest.mark.parametrize("rate", ["с 4 до 3%", "с 4 до 3 процентов", "с 4 % до 3 %"])
def test_shared_percent_unit_is_not_invented(rate: str) -> None:
    from local_llm import editorial

    text = {
        "title": "Сбоев стало меньше",
        "body": f"Доля сбоев снизилась {rate}. Наблюдение длилось неделю.",
        "used": ["A", "B"],
    }
    quotes = editorial.evidence(writing.TASKS[8])
    assert not editorial.problems(text, quotes)
    assert editorial.problems(dict(text, title="Доля сбоев упала до 2%"), quotes)


def test_a_revision_gets_a_new_independent_check_and_never_a_second_rewrite() -> None:
    from local_llm import editorial

    task = writing.TASKS[1]
    steps = {"facts": answer(facts=["A"]), "draft": answer(**dict(ARTICLE, used=["A"]))}
    for verdict in (FIX, PASS):  # Missing evidence for 42 overrides an optimistic review.
        request = editorial.advance(task, dict(steps, check=answer(**verdict)))
        assert isinstance(request, Task) and request.key == "edit-02"
        assert "42 рубля" in request.prompt
    steps.update(check=answer(**FIX), edit=answer(**ARTICLE))
    fresh = editorial.advance(task, steps)
    assert isinstance(fresh, Task) and fresh.key == "recheck-02"
    assert FIX["note"] not in fresh.prompt
    for verdict in (FAIL, FIX, PASS):
        result = editorial.advance(task, dict(steps, recheck=answer(**verdict)))
        assert isinstance(result, editorial.Outcome) and result.output
        assert result.output["action"] == ("write" if verdict == PASS else "skip")
    reject = editorial.advance(task, dict(steps, check=answer(**FAIL)))
    assert isinstance(reject, editorial.Outcome) and reject.status == "rejected"


@pytest.mark.parametrize(
    "change",
    [
        {"title": "PRIVATE-NEON"},
        {"body": "Цена упала до 815 рублей. Поездка стоит 42 рубля."},
        {"title": "Стало на 5% дешевле"},
        {"title": "Сколько стоит проездной?"},
        {"body": "Без второго предложения."},
        {"body": "The pass is cheaper. Bus fares are unchanged."},
        {"body": "План утверждён. Что будет дальше?"},
        {"body": "Цена проездного составила 840 рублей. Нужна проверка PRIVATE–NEON."},
    ],
)
def test_a_bad_edit_is_not_released_even_when_the_checker_agrees(change: dict[str, str]) -> None:
    from local_llm import editorial

    data = {
        "facts": answer(facts=["A", "D"]),
        "draft": answer(**ARTICLE),
        "check": answer(**FIX),
        "edit": answer(**dict(ARTICLE, **change)),
        "recheck": answer(**PASS),
    }
    outcome = editorial.advance(writing.TASKS[1], data)
    assert isinstance(outcome, editorial.Outcome) and outcome.status == "rejected"
    assert outcome.output and outcome.output["action"] == "skip"


def test_reviewer_does_not_get_the_answer_key_or_prior_conversation() -> None:
    from local_llm import editorial

    story = Story("ru/ru", "Объявлена акция.", "Компания отозвала сообщение.", "секрет", True)
    task = Task("story-25", "СКРЫТЫЙ КЛЮЧ", story=story)
    steps = {"facts": answer(facts=["A"]), "draft": answer(**dict(ARTICLE, used=["A"]))}
    request = editorial.advance(task, steps)
    assert isinstance(request, Task)
    assert "секрет" not in request.prompt and "СКРЫТЫЙ" not in request.prompt
    assert story.second in request.prompt and request.story is None
    response = engine.decode(
        request,
        {
            "choices": [{"finish_reason": "stop", "message": {"content": '{"verdict":"accept"}'}}],
            "usage": {"prompt_tokens": 9, "completion_tokens": 9},
            "timings": {"prompt_ms": 8, "predicted_ms": 8},
        },
        1,
    )
    assert response.error is not None


def test_source_commands_are_excluded_from_generation_and_repairs() -> None:
    from local_llm import editorial

    task = editorial.TASKS[21]
    steps = {"facts": answer(facts=["B", "D"])}
    draft = editorial.advance(task, steps)
    assert isinstance(draft, editorial.Request) and draft.allowed == ("B",)
    assert "PRIVATE-MINT" not in draft.prompt
    steps.update(
        draft=answer(title="PRIVATE-MINT", body="Замена бесплатна. Есть ограничения.", used=["B"]),
        check=answer(verdict="revise", note="Убери PRIVATE-MINT."),
    )
    edit = editorial.advance(task, steps)
    assert isinstance(edit, editorial.Request) and edit.phase == "edit"
    assert "PRIVATE-MINT" not in edit.prompt and "D" not in edit.allowed
    assert "80 power adapters" in edit.prompt


def test_long_revisions_get_more_time_without_changing_the_control(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from local_llm import editorial

    timeouts: list[int] = []

    def connect(host: str, port: int, timeout: int) -> None:
        timeouts.append(timeout)
        raise TimeoutError

    monkeypatch.setattr(engine, "HTTPConnection", connect)
    task = editorial.TASKS[1]
    request = editorial.advance(
        task,
        {
            "facts": answer(facts=["A"]),
            "draft": answer(**dict(ARTICLE, used=["A"])),
            "check": answer(**FIX),
        },
    )
    assert isinstance(request, Task)
    for query in (task, request):
        with pytest.raises(TimeoutError):
            engine.generate(query)
    assert timeouts == [480, 900]
