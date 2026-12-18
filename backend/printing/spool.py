"""CUPS on the Pi. Keep IPP states separate from the application's delivery decisions."""

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from common.print_job import State

# IPP job-state (RFC 8011, 5.3.7). Never infer completion from an empty queue.
JOB_STATES = {
    3: State.PENDING,
    4: State.HELD,
    5: State.PROCESSING,
    6: State.STOPPED,
    7: State.CANCELED,
    8: State.ABORTED,
    9: State.COMPLETED,
}


class QueueError(Exception):
    """Only application-authored messages may reach the console."""


def _reasons(values: object) -> set[str]:
    # pycups can return a single keyword or a list of keywords.
    if isinstance(values, str):
        return {values}
    if isinstance(values, list):
        return {item for item in values if isinstance(item, str)}
    return set()


@contextmanager
def _request() -> Iterator[None]:
    # pycups can raise IPPError, HTTPError or an OS error. Its diagnostics
    # can contain private job names and URIs.
    try:
        yield
    except QueueError:
        raise
    except Exception as exc:
        raise QueueError("CUPS did not confirm the request.") from exc


@dataclass(frozen=True)
class Observation:
    job_id: int
    state: State
    held_documents: int | None


@dataclass
class CupsQueue:
    name: str
    client: Any

    @classmethod
    def connect(cls) -> "CupsQueue":
        name = os.getenv("PRINT_QUEUE", "EPSON_L18050")
        socket = Path(os.getenv("CUPS_SERVER", "/run/cups/cups.sock"))
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,127}", name):
            raise QueueError("Invalid printer name.")
        if not socket.is_absolute() or not socket.is_socket():
            raise QueueError("Local CUPS socket unavailable.")
        with _request():
            import cups  # type: ignore[import-not-found]

            return cls(name, cups.Connection(host=str(socket)))

    def check(self) -> None:
        with _request():
            attributes = self.client.getPrinterAttributes(
                name=self.name,
                requested_attributes=[
                    "printer-state",
                    "printer-state-reasons",
                    "printer-is-accepting-jobs",
                    "job-hold-until-supported",
                ],
            )
        if attributes.get("printer-is-accepting-jobs") is not True:
            raise QueueError("Printer is not accepting jobs.")
        if attributes.get("printer-state") not in (3, 4):
            raise QueueError("Printer is stopped or unavailable.")
        reasons = _reasons(attributes.get("printer-state-reasons"))
        if any(reason.endswith("-error") or reason.startswith("offline") for reason in reasons):
            raise QueueError("Printer reports a device fault or is offline.")
        paper_faults = ("media-empty", "media-needed", "media-jam")
        if any(reason.startswith(paper_faults) for reason in reasons):
            raise QueueError("Printer reports a paper problem.")
        if reasons.intersection({"paused", "moving-to-paused", "shutdown"}):
            raise QueueError("Printer cannot process the job.")
        if "indefinite" not in attributes.get("job-hold-until-supported", []):
            raise QueueError("Printer does not support holding a job.")

    def create_held(self, title: str) -> int:
        options = {
            "job-hold-until": "indefinite",
            "media": "A4",
            "MediaType": "PLAIN_NORMAL",
            "Ink": "COLOR",
            "copies": "1",
            "number-up": "1",
            "sides": "one-sided",
        }
        with _request():
            job_id = self.client.createJob(self.name, title, options)
            if type(job_id) is not int or job_id <= 0:
                raise QueueError("CUPS did not return a job ID.")
        return job_id

    def upload(self, title: str, job_id: int, pdf: bytes) -> None:
        # Some printers silently substitute unsupported job options. Check
        # the empty job, including its actual hold, before sending any bytes.
        empty = self.lookup(title, job_id)
        if empty is None or empty.held_documents != 0:
            raise QueueError("CUPS did not confirm an empty held job.")
        with _request():
            # Start and write return HTTP Continue. Finish returns an IPP status.
            status = self.client.startDocument(self.name, job_id, "issue.pdf", "application/pdf", 1)
            if status != 100 or self.client.writeRequestData(pdf, len(pdf)) != 100:
                raise QueueError("CUPS interrupted the upload.")
            if self.client.finishDocument(self.name) != 0:
                raise QueueError("CUPS did not confirm the document.")

    def lookup(self, title: str, job_id: int | None) -> Observation | None:
        # A CUPS ID can be reused. Get-Jobs includes the owner's unique job
        # title even on installations that hide it in Get-Job-Attributes.
        with _request():
            jobs = self.client.getJobs(
                which_jobs="all",
                my_jobs=True,
                requested_attributes=[
                    "job-id",
                    "job-name",
                    "job-printer-uri",
                    "job-state",
                    "job-state-reasons",
                    "job-hold-until",
                    "number-of-documents",
                ],
            )
        matches = [
            (key, attrs)
            for key, attrs in jobs.items()
            if attrs.get("job-name") == title
            and urlsplit(attrs.get("job-printer-uri", "")).path == f"/printers/{self.name}"
        ]
        if len(matches) != 1:
            return None
        key, attrs = matches[0]
        if type(key) is not int or key <= 0 or (job_id is not None and key != job_id):
            return None
        state = JOB_STATES.get(attrs.get("job-state"), State.UNKNOWN)
        count = attrs.get("number-of-documents")
        held = state == State.HELD and attrs.get("job-hold-until") == "indefinite"
        if count == 0 and state in (State.PENDING, State.PROCESSING, State.COMPLETED):
            state = State.UNKNOWN
        if state == State.COMPLETED:
            reasons = _reasons(attrs.get("job-state-reasons"))
            if "job-completed-with-errors" in reasons:
                state = State.COMPLETED_WITH_ERRORS
            elif "job-completed-with-warnings" in reasons:
                state = State.COMPLETED_WITH_WARNINGS
        return Observation(key, state, count if held and type(count) is int else None)

    def release(self, job_id: int) -> None:
        with _request():
            self.client.setJobHoldUntil(job_id, "no-hold")
