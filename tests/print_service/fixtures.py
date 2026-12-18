import hashlib
import json
from pathlib import Path
from typing import Any

from pypdf import PdfWriter


def layout(folder: Path, pages: int = 2, width: int = 595) -> Path:
    pdf = folder / "issue.pdf"
    with PdfWriter() as writer:
        for _ in range(pages):
            writer.add_blank_page(width=width, height=842)
        writer.write(pdf)
    report = {
        "number": 6,
        "status": "ready",
        "pages": [{"stories": ["story"], "qr_verified": 1}] * pages,
        "errors": [],
        "warnings": ["private note"],
        "pdf_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
    }
    (folder / "report.json").write_text(json.dumps(report))
    return folder


class VirtualCups:
    def __init__(self) -> None:
        self.jobs: dict[int, dict[str, Any]] = {}
        self.payload = b""
        self.accepting = True
        self.printer_state = 3
        self.reasons = ["none"]
        self.releases: list[int] = []
        self.receiving: int | None = None

    def getPrinterAttributes(self, name: str, requested_attributes: list[str]) -> dict[str, Any]:
        assert name == "EPSON_L18050"
        attributes = {
            "printer-state": self.printer_state,
            "printer-is-accepting-jobs": self.accepting,
            "job-hold-until-supported": ["no-hold", "indefinite"],
            "printer-state-reasons": self.reasons,
        }
        return {key: attributes[key] for key in requested_attributes}

    def createJob(self, name: str, title: str, options: dict[str, str]) -> int:
        job_id = len(self.jobs) + 77
        self.jobs[job_id] = {
            **options,
            "job-name": title,
            "job-printer-uri": f"ipp://localhost/printers/{name}",
            "job-state": 4 if options.get("job-hold-until") == "indefinite" else 3,
            "number-of-documents": 0,
        }
        return job_id

    def startDocument(
        self, name: str, job_id: int, filename: str, mime: str, last_document: int
    ) -> int:
        assert name == "EPSON_L18050" and mime == "application/pdf"
        assert filename == "issue.pdf" and last_document == 1
        self.receiving = job_id
        return 100

    def writeRequestData(self, data: bytes, length: int) -> int:
        self.payload += data[:length]
        return 100

    def finishDocument(self, name: str) -> int:
        assert self.receiving is not None
        self.jobs[self.receiving]["number-of-documents"] = 1
        self.receiving = None
        return 0

    def getJobs(
        self, which_jobs: str, my_jobs: bool, requested_attributes: list[str]
    ) -> dict[int, dict[str, Any]]:
        assert my_jobs and which_jobs == "all"
        return {
            key: {k: v for k, v in job.items() if k in requested_attributes}
            for key, job in self.jobs.items()
        }

    def setJobHoldUntil(self, job_id: int, value: str) -> None:
        assert value == "no-hold"
        self.releases.append(job_id)
        self.jobs[job_id].update({"job-state": 3, "job-hold-until": value})
