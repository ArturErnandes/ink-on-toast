"""Time and resource accounting must not bill the gap between two SSH sessions."""

from pathlib import Path


def test_idle_swapping_is_not_attributed_to_the_model(tmp_path: Path) -> None:
    from local_llm.metrics import Measurements

    proc = tmp_path / "proc"
    proc.mkdir()
    vm = proc / "vmstat"
    data = Measurements()
    for i in (0, 10):
        vm.write_text(f"pswpout {i}")
        data.sample(None, root=tmp_path)
    data.begin_pass()
    for i in (700, 703):
        vm.write_text(f"pswpout {i}")
        data.sample(None, root=tmp_path)
    assert data.swap_pages == 13


def test_all_model_estimate_needs_both_types_for_each_candidate() -> None:
    from local_llm.engine import Answer
    from local_llm.report import total_remaining

    a = Answer(20, 200, 10, 18000, 2000, {"keep": []}, None)
    b = Answer(60, 300, 120, 30000, 30000, {"action": "skip"}, None)
    batch = {"rank-01": a, "story-01": b}
    assert total_remaining({"one": batch, "two": {}}) is None
    assert total_remaining({"one": batch, "two": batch, "three": batch}) == 3420


def test_selection_separates_prefilter_from_the_model() -> None:
    from local_llm.engine import Answer
    from local_llm.report import TASKS, selection

    result = {
        t.key: Answer(2, 10, 1, 1000, 1000, {"keep": list(range(1, 9))}, None)
        for t in TASKS
        if t.cards
    }
    assert selection(result, 40) == (7, 7, 33, 0)
    assert selection(result, 200) == (10, 10, 190, 0)
    result["rank-01"] = Answer(20, 200, 10, 18000, 2000, None, "invalid_json")
    checked = selection(result, 40)
    assert checked and checked[3] == 1 and checked[0] > checked[1]


def test_five_story_estimate_uses_written_text_and_counts_selection_once() -> None:
    from local_llm.engine import Answer
    from local_llm.report import scenario

    responses = {f"rank-{i:02}": Answer(10, 20, 4, 5, 5, {"keep": []}, None) for i in range(1, 6)}
    responses["story-01"] = Answer(60, 100, 17, 20, 30, {"action": "write"}, None)
    responses["story-02"] = Answer(15, 100, 8, 5, 8, {"action": "skip"}, None)
    assert scenario(responses, 40) == 350
    assert scenario(responses, 200) is None
    responses["rank-01"] = Answer(20, 200, 10, 18000, 2000, None, "token_limit")
    assert scenario(responses, 40) is None
