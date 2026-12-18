"""Compose a local issue and publish only verified PDFs as issue.pdf."""

import argparse
import hashlib
import json
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from playwright.sync_api import Error as BrowserError

from common.edition import load_issue
from common.logger import get_logger

from .browser import chromium
from .checks import MIN_FILL, PageReport, verify
from .compositor import OversizedBlock, compose, proof


@dataclass(frozen=True)
class LayoutRun:
    folder: Path
    number: int
    pages: int
    warnings: list[str]
    errors: list[str]


def write_report(
    folder: Path,
    number: int,
    pages: list[PageReport],
    warnings: list[str],
    errors: list[str],
    pdf: bytes,
) -> None:
    report = {
        "number": number,
        "status": "draft" if errors else "ready",
        "pages": pages,
        "warnings": warnings,
        "errors": errors,
    }
    if not errors:
        report["pdf_sha256"] = hashlib.sha256(pdf).hexdigest()
    pending = folder / ".report.json.tmp"
    try:
        pending.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        pending.replace(folder / "report.json")
    except OSError:
        pending.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("issue", type=Path)
    parser.add_argument("--output", "-o", type=Path, default=Path("output"))
    args = parser.parse_args()
    run = build(args.issue, args.output)
    if run is None:
        return 1
    logger = get_logger("layout")
    if run.errors:
        logger.error("Issue %03d: draft saved at %s", run.number, run.folder / "draft.pdf")
        for error in run.errors:
            logger.error("Issue %03d: %s", run.number, error)
        return 1
    for warning in run.warnings:
        logger.warning("Issue %03d: %s", run.number, warning)
    logger.info(
        "Issue %03d: %d pages, PDF ready at %s", run.number, run.pages, run.folder / "issue.pdf"
    )
    return 0


def build(path: Path, output: Path) -> LayoutRun | None:
    """Return this run's directory and checks. The caller owns its final location."""
    logger = get_logger("layout")
    try:
        issue = load_issue(path)
    except (OSError, ValueError):
        logger.error("Invalid issue or missing asset. Run the edition validator.")
        return None

    try:
        errors: list[str] = []
        with chromium(issue, path.parent) as press:
            try:
                html = compose(issue, press)
            except OversizedBlock as exc:
                errors.append(str(exc))
                html = [proof(issue)]
            pdf, pages = press.print_pages(html)
        # Keep each run separate. A failed rerun cannot replace an archived edition.
        output.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(dir=output, prefix=f"{issue.number:03}-"))
        draft = folder / "draft.pdf"
        draft.write_bytes(pdf)
        results, checks = verify(issue, pdf, pages, folder)
        errors.extend(checks)
        warnings = [
            f"Page {n}: only {fill:.0%} of the printable body is used"
            for n, result in enumerate(results, 1)
            if (fill := result["fill_ratio"]) is not None and fill < MIN_FILL
        ]
        # A ready report is the final publication marker. Keep the PDF as a
        # draft if either the rename or the atomic report write fails.
        ready = folder / "issue.pdf"
        if not errors:
            try:
                draft.rename(ready)
                write_report(folder, issue.number, results, warnings, errors, pdf)
            except OSError as exc:
                if ready.exists():
                    ready.replace(draft)
                errors.append(f"Could not publish issue ({type(exc).__name__})")
        if errors:
            write_report(folder, issue.number, results, warnings, errors, pdf)
        return LayoutRun(folder, issue.number, len(pages), warnings, errors)
    except (OSError, BrowserError, ValueError) as exc:
        logger.error(
            "Issue %03d: layout failed (%s). No PDF released.", issue.number, type(exc).__name__
        )
        return None


if __name__ == "__main__":
    sys.exit(main())
