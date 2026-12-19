import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from common.news import ResearchRequest, Topic


def test_only_confirmed_requests_queue_and_no_private_text_in_receipt(db: Engine) -> None:
    from news import NewsError, research

    receipt = research.submit(db, "m27", "Поищи про космос", confirm_first=True)
    assert receipt["state"] == "unconfirmed" and "космос" not in str(receipt)
    assert research.next_request(db) is None
    request_id = int(str(receipt["id"]))
    confirmed = research.confirm(db, request_id)
    assert confirmed["state"] == "queued"
    assert research.submit(db, "m27", "Поищи про космос", confirm_first=True) == confirmed
    assert research.next_request(db) == confirmed
    with pytest.raises(NewsError):
        research.submit(db, "m27", "Другой запрос")
    with Session(db) as session:
        assert session.scalar(select(Topic)) is None
        assert session.scalars(select(ResearchRequest.prompt)).all() == ["Поищи про космос"]


def test_one_ready_research_per_issue_in_submission_order(db: Engine) -> None:
    from news import NewsError, research

    first = research.submit(db, "m01", "Investigate cameras")
    second = research.submit(db, "m02", "Research lenses")
    third = research.submit(db, "m03", "Investigate storage")
    assert research.next_request(db) == first
    assert research.next_request(db, ready=True) is None
    with Session(db) as session, session.begin():
        for row in session.scalars(
            select(ResearchRequest).where(ResearchRequest.request_key != "m01")
        ):
            row.state = "ready"
    picked = research.next_request(db, ready=True)
    assert picked and picked["id"] == second["id"]
    assert research.next_request(db, ready=True) == picked
    research.cancel(db, int(str(second["id"])))
    with pytest.raises(NewsError):
        research.confirm(db, int(str(second["id"])))
    other = research.next_request(db, ready=True)
    assert other and other["id"] == third["id"]
    assert research.next_request(db) == first
