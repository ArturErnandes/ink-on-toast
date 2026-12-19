"""Acceptance cases for coverage, prioritisation and structured responses."""

from collections import Counter
from collections.abc import Mapping

import pytest


def test_writer_has_balanced_unlabelled_pairs_and_two_unsolvable_cases() -> None:
    from local_llm.cases import STORIES, workload

    assert Counter(s.languages for s in STORIES) == {"ru/ru": 4, "ru/en": 4, "en/en": 4}
    assert sum(s.defer for s in STORIES) == 2
    tasks = workload()
    assert len({t.key for t in tasks}) == len(tasks)
    assert [t.story for t in tasks if t.story] == list(STORIES)
    for task in tasks:
        if task.story:
            assert task.story.first in task.prompt and task.story.second in task.prompt
            assert task.story.check not in task.prompt


def test_tail_recall_and_priority_survive_duplicates_in_both_sizes() -> None:
    from local_llm.cases import IMPORTANT, corpus, shortlist, workload

    cards = corpus()
    assert len(cards) == 1257
    assert cards[-1].event == "recall"
    assert sum(c.event == "circles" for c in cards) == 20
    for budget in (40, 200):
        selected = shortlist(cards, budget)
        events = [c.event for c in selected]
        assert len(set(events)) == budget
        assert "recall" in events and events.count("chip") == 1
        assert next(c for c in selected if c.event == "chip").priority
        assert "circles" in events  # One unlabelled negative control, not twenty votes.
        assert selected == shortlist(list(reversed(cards)), budget)
        assert set(events).issuperset(IMPORTANT)
    batches = [t for t in workload() if t.cards]
    assert [c for t in batches for c in t.cards] == shortlist(cards, 200)
    assert all(c.headline in t.prompt for t in batches for c in t.cards)


def test_invalid_selectors_cannot_credit_cards_outside_the_batch() -> None:
    from local_llm.cases import workload

    batch = workload()[0]
    assert batch.checked({"keep": [1]}) == {"keep": [1]}
    for value in ([True], [0], [9], [-1], [1, 1], "1", None):
        with pytest.raises(ValueError):
            batch.checked({"keep": value})


def test_unverified_references_empty_copy_or_hidden_reasoning_are_rejected() -> None:
    from local_llm.cases import workload

    task = workload()[1]
    note = {"action": "write", "title": "Заголовок", "body": "Текст.", "sources": [1, 2]}
    assert task.checked(note) == note
    bad: Mapping[str, object]
    for bad in (
        {"action": "edit"},
        {"title": " "},
        {"body": ""},
        {"sources": [3]},
        {"sources": []},
        {"body": "<think>test</think>"},
        {"body": "\x1b[31m"},
        {"url": "https://untrusted.invalid/"},
        {"sources": [True]},
    ):
        with pytest.raises(ValueError):
            task.checked({**note, **bad})
    assert task.checked({"action": "skip", "title": "", "body": "", "sources": []})
