"""Exercise the actual IPP arguments and responses through a local CUPS double."""

import pytest

from common.print_job import State
from printing.spool import CupsQueue, QueueError

from .fixtures import VirtualCups


@pytest.mark.parametrize(
    "reason",
    ["offline-report", "media-jam-error", "paused", "media-empty-warning", "media-needed"],
)
def test_accepting_queue_with_explicit_device_fault_is_not_ready(reason: str) -> None:
    server = VirtualCups()
    server.reasons = [reason]
    with pytest.raises(QueueError):
        CupsQueue("EPSON_L18050", server).check()


def test_low_supply_warning_is_not_a_stopped_queue() -> None:
    server = VirtualCups()
    server.reasons = ["marker-supply-low-warning"]
    CupsQueue("EPSON_L18050", server).check()


def test_stages_exact_pdf_with_the_validated_epson_settings() -> None:
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)
    queue.check()
    content = b"%PDF-1.6\n\x00" + bytes(range(256)) * 1024
    job = queue.create_held("example")
    queue.upload("example", job, content)
    assert job == 77
    assert server.payload == content
    assert server.jobs[job]["job-state"] == 4
    assert server.jobs[job]["number-of-documents"] == 1
    settings = {
        "media": "A4",
        "Ink": "COLOR",
        "MediaType": "PLAIN_NORMAL",
        "sides": "one-sided",
        "number-up": "1",
        "copies": "1",
    }
    assert settings.items() <= server.jobs[job].items()
    queue.release(job)
    assert server.jobs[job]["job-state"] == 3


@pytest.mark.parametrize(
    "code,state",
    [
        (3, State.PENDING),
        (4, State.HELD),
        (5, State.PROCESSING),
        (6, State.STOPPED),
        (7, State.CANCELED),
        (8, State.ABORTED),
        (9, State.COMPLETED),
        (90, State.UNKNOWN),
    ],
)
def test_ipp_state_is_distinct_from_acceptance(code: int, state: State) -> None:
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)
    job = queue.create_held("unique")
    queue.upload("unique", job, b"pdf")
    server.jobs[job]["job-state"] = code
    result = queue.lookup("unique", job)
    assert result is not None and result.state == state
    assert result.held_documents == (1 if code == 4 else None)


def test_identity_requires_a_unique_title_on_the_right_queue_and_matching_id() -> None:
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)
    assert queue.lookup("unique", None) is None
    job = queue.create_held("unique")
    assert queue.lookup("other", job) is None
    assert queue.lookup("unique", job + 1) is None
    assert CupsQueue("OTHER", server).lookup("unique", job) is None
    seen = queue.lookup("unique", job)
    assert seen and seen.held_documents == 0
    queue.create_held("unique")
    assert queue.lookup("unique", None) is None


@pytest.mark.parametrize("where", ["startDocument", "writeRequestData", "finishDocument"])
def test_rejected_document_is_never_treated_as_accepted(
    where: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = VirtualCups()
    monkeypatch.setattr(server, where, lambda *args: 500)
    queue = CupsQueue("EPSON_L18050", server)
    job = queue.create_held("example")
    with pytest.raises(QueueError):
        queue.upload("example", job, b"data")
    assert not server.releases
