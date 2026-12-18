"""Use the migrated PostgreSQL schema in a transaction private to each test."""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier, local
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Connection, Engine, create_engine, inspect, select, text

from common.database import database_url
from common.print_job import PrintJob, State
from printing.delivery import DeliveryError, status, submit
from printing.release import Release, load_release
from printing.spool import CupsQueue, QueueError

from .fixtures import VirtualCups, layout

pytestmark = pytest.mark.skipif("POSTGRES_HOST" not in os.environ, reason="Requires PostgreSQL")


@pytest.fixture
def db() -> Iterator[Connection]:
    engine = create_engine(database_url())
    with engine.connect() as connection, connection.begin() as transaction:
        # Shadow persistent rows and roll the entire test back on this connection.
        connection.execute(
            text("CREATE TEMP TABLE print_jobs (LIKE public.print_jobs INCLUDING ALL)")
        )
        yield connection
        transaction.rollback()
    engine.dispose()


def test_migration_protects_issue_numbers() -> None:
    engine = create_engine(database_url())
    schema = inspect(engine)
    assert schema.has_table("print_jobs")
    assert schema.get_pk_constraint("print_jobs")["constrained_columns"] == ["issue_number"]
    engine.dispose()


@pytest.fixture
def shared_db() -> Iterator[Engine]:
    # A connection-private temporary table cannot exercise competing commits.
    # Qualify every ORM query with a new test-only schema, with no public fallback.
    schema = f"print_test_{uuid4().hex}"
    engine = create_engine(
        database_url(), execution_options={"schema_translate_map": {None: schema}}
    )
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
        statement = f"CREATE TABLE {schema}.print_jobs (LIKE public.print_jobs INCLUDING ALL)"
        conn.execute(text(statement))
    try:
        yield engine
    finally:
        with engine.begin() as conn:
            conn.execute(text(f"DROP TABLE {schema}.print_jobs"))
            conn.execute(text(f"DROP SCHEMA {schema}"))
        engine.dispose()


@pytest.fixture
def issue(tmp_path: Path) -> Release:
    return load_release(layout(tmp_path))


def test_repeat_after_restart_reconciles_the_original_job(db: Connection, issue: Release) -> None:
    server = VirtualCups()
    job = submit(db, issue, CupsQueue("EPSON_L18050", server))
    assert job.state == State.PENDING and job.cups_job_id == 77
    assert server.payload == issue.pdf
    server.jobs[77]["job-state"] = 5
    assert submit(db, issue, CupsQueue("EPSON_L18050", server)).state == State.PROCESSING
    server.jobs[77]["job-state"] = 9
    assert status(db, 6, CupsQueue("EPSON_L18050", server)).state == State.COMPLETED
    assert server.releases == [77]
    assert len(server.jobs) == 1
    server.jobs.clear()
    assert submit(db, issue, CupsQueue("EPSON_L18050", server)).state == State.COMPLETED
    assert not server.jobs


def test_simultaneous_first_submissions_only_upload_and_release_once(
    shared_db: Engine, issue: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)
    both_ready = Barrier(2, timeout=5)
    worker = local()
    check = queue.check

    def synchronized_check() -> None:
        check()
        if not hasattr(worker, "ready"):
            worker.ready = True
            both_ready.wait()

    # Both processes have observed an empty ledger before either can insert.
    monkeypatch.setattr(queue, "check", synchronized_check)
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(submit, shared_db, issue, queue) for _ in range(2)]
        results = [attempt.result(timeout=10) for attempt in attempts]
    assert results[0].token == results[1].token
    assert status(shared_db, issue.number, queue).state == State.PENDING
    assert len(server.jobs) == 1 and server.payload == issue.pdf
    assert server.releases == [77]


@pytest.mark.parametrize("reason", ["paused", "rejecting"])
def test_offline_preflight_does_not_consume_the_issue(
    db: Connection, issue: Release, reason: str
) -> None:
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)
    if reason == "paused":
        server.printer_state = 5
    else:
        server.accepting = False
    with pytest.raises(QueueError):
        submit(db, issue, queue)
    assert db.scalar(text("SELECT count(*) FROM print_jobs")) == 0
    assert not server.jobs
    server.printer_state, server.accepting = 3, True
    assert submit(db, issue, queue).state == State.PENDING


def test_stopped_after_upload_reports_the_held_job_and_resumes_only_on_submit(
    db: Connection,
    issue: Release,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)
    finish = server.finishDocument

    def stop_after_upload(name: str) -> int:
        result = finish(name)
        server.printer_state = 5
        return result

    monkeypatch.setattr(server, "finishDocument", stop_after_upload)
    job = submit(db, issue, queue)
    assert job.state == State.HELD and job.release_pending and job.cups_job_id == 77
    assert "stopped" in caplog.text and "job 77 held" in caplog.text
    server.printer_state = 3
    assert status(db, issue.number, queue).state == State.HELD
    assert not server.releases
    assert submit(db, issue, queue).state == State.PENDING
    assert server.releases == [77] and server.payload == issue.pdf


def test_another_pdf_queue_or_issue_number_cannot_bypass_the_reservation(
    db: Connection, issue: Release
) -> None:
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)
    submit(db, issue, queue)
    with pytest.raises(DeliveryError):
        submit(db, replace(issue, digest="f" * 64), queue)
    with pytest.raises(DeliveryError):
        submit(db, replace(issue, number=7), queue)
    with pytest.raises(DeliveryError):
        submit(db, issue, CupsQueue("OTHER", server))
    assert len(server.jobs) == 1


def test_unconfirmed_upload_stays_held_even_if_the_server_received_bytes(
    db: Connection, issue: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)
    finish = server.finishDocument

    def disconnect(name: str) -> None:
        finish(name)
        raise OSError("private CUPS diagnostic")

    monkeypatch.setattr(server, "finishDocument", disconnect)
    job = submit(db, issue, queue)
    assert job.cups_job_id == 77 and job.state == State.HELD
    assert submit(db, issue, queue).state == State.HELD
    assert len(server.jobs) == 1 and not server.releases


def test_job_id_is_committed_before_any_pdf_data_is_sent(
    shared_db: Engine, issue: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = VirtualCups()
    start = server.startDocument
    before_upload = []

    def observe(*args: Any) -> int:
        with shared_db.connect() as observer:
            before_upload.append(observer.scalar(text_query))
        return start(*args)

    text_query = select(PrintJob.cups_job_id).where(PrintJob.issue_number == issue.number)
    monkeypatch.setattr(server, "startDocument", observe)
    submit(shared_db, issue, CupsQueue("EPSON_L18050", server))
    assert before_upload == [77]


def test_no_document_if_cups_ignored_the_hold_request(
    db: Connection, issue: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = VirtualCups()
    create = server.createJob

    def ignore_hold(name: str, title: str, options: dict[str, str]) -> int:
        return create(name, title, {**options, "job-hold-until": "no-hold"})

    monkeypatch.setattr(server, "createJob", ignore_hold)
    queue = CupsQueue("EPSON_L18050", server)
    assert submit(db, issue, queue).state == State.UNKNOWN
    assert submit(db, issue, queue).state == State.UNKNOWN
    assert not server.payload and not server.releases
    assert len(server.jobs) == 1


def test_release_happens_after_the_id_is_durable_and_a_lost_reply_is_safe(
    db: Connection, issue: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)
    release = server.setJobHoldUntil

    def disconnect(job_id: int, value: str) -> None:
        assert db.scalar(text("SELECT cups_job_id FROM print_jobs")) == job_id
        assert not db.scalar(text("SELECT release_pending FROM print_jobs"))
        release(job_id, value)
        raise OSError("lost response")

    monkeypatch.setattr(server, "setJobHoldUntil", disconnect)
    assert submit(db, issue, queue).state == State.PENDING
    server.jobs[77]["job-state"] = 9
    assert submit(db, issue, queue).state == State.COMPLETED
    assert server.releases == [77] and len(server.jobs) == 1


def test_crash_after_upload_status_is_read_only_explicit_submit_resumes_same_job(
    db: Connection, issue: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)

    lookup = server.getJobs

    def crash(**kwargs: Any) -> object:
        if server.jobs[77]["number-of-documents"] == 1:
            raise SystemExit(99)
        return lookup(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(server, "getJobs", crash)
        with pytest.raises(SystemExit):
            submit(db, issue, queue)
    assert status(db, 6, queue).state == State.HELD
    assert not server.releases
    assert submit(db, issue, queue).state == State.PENDING
    assert server.releases == [77] and len(server.jobs) == 1


@pytest.mark.parametrize("reason", ["purged", "other-job", "held-by-operator"])
def test_missing_reused_or_manually_held_job_never_triggers_a_reprint(
    db: Connection, issue: Release, reason: str
) -> None:
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)
    submit(db, issue, queue)
    if reason == "purged":
        server.jobs.clear()
    elif reason == "other-job":
        server.jobs[77]["job-name"] = "Another job"
    else:
        server.jobs[77].update({"job-state": 4, "job-hold-until": "indefinite"})
    before = len(server.jobs)
    result = submit(db, issue, queue)
    assert result.state == (State.HELD if reason == "held-by-operator" else State.UNKNOWN)
    assert len(server.jobs) == before and server.releases == [77]


@pytest.mark.parametrize("code,state", [(7, State.CANCELED), (8, State.ABORTED)])
def test_unsuccessful_terminal_state_survives_history_cleanup(
    db: Connection, issue: Release, code: int, state: State
) -> None:
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)
    submit(db, issue, queue)
    server.jobs[77]["job-state"] = code
    assert status(db, issue.number, queue).state == state
    server.jobs.clear()
    assert submit(db, issue, queue).state == state
    assert not server.jobs


@pytest.mark.parametrize("outcome", ["errors", "warnings"])
def test_completed_job_keeps_the_ipp_outcome_even_after_history_cleanup(
    db: Connection, issue: Release, outcome: str
) -> None:
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)
    submit(db, issue, queue)
    reason = f"job-completed-with-{outcome}"
    server.jobs[77].update(
        {"job-state": 9, "job-state-reasons": [reason] if outcome == "errors" else reason}
    )
    assert status(db, issue.number, queue).state.value == f"completed_with_{outcome}"
    server.jobs.clear()
    assert submit(db, issue, queue).state.value == f"completed_with_{outcome}"
    assert not server.jobs


def test_interrupted_creation_is_reconciled_by_title_without_upload_or_second_job(
    db: Connection, issue: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = VirtualCups()
    create = server.createJob
    queue = CupsQueue("EPSON_L18050", server)

    def disconnect(name: str, title: str, options: dict[str, str]) -> None:
        create(name, title, options)
        raise OSError("response lost")

    monkeypatch.setattr(server, "createJob", disconnect)
    job = submit(db, issue, queue)
    assert job.cups_job_id == 77 and job.state == State.HELD
    assert submit(db, issue, queue).state == State.HELD
    assert len(server.jobs) == 1 and not server.payload and not server.releases


def test_query_failure_keeps_job_identity_until_cups_returns(
    db: Connection, issue: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = VirtualCups()
    queue = CupsQueue("EPSON_L18050", server)
    submit(db, issue, queue)

    def offline(**kwargs: object) -> None:
        raise OSError("offline")

    with monkeypatch.context() as patch:
        patch.setattr(server, "getJobs", offline)
        job = status(db, issue.number, queue)
        assert job.state == State.UNKNOWN and job.cups_job_id == 77
    server.jobs[77]["job-state"] = 9
    assert submit(db, issue, queue).state == State.COMPLETED
    assert server.releases == [77]
