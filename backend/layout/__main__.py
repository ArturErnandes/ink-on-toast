"""Compose a local issue and publish only verified PDFs as issue.pdf."""

import argparse
import json
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import Error as BrowserError

from common.edition import load_issue

from .browser import chromium
from .checks import MIN_FILL, PageReport, verify
from .compositor import OversizedBlock, compose, proof


def write_report(
    folder: Path, number: int, pages: list[PageReport], warnings: list[str], errors: list[str]
) -> None:
    report = {
        "number": number,
        "status": "draft" if errors else "ready",
        "pages": pages,
        "warnings": warnings,
        "errors": errors,
    }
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
    try:
        issue = load_issue(args.issue)
    except (OSError, ValueError):
        print("Invalid issue or missing asset. Run the edition validator.", file=sys.stderr)
        return 1

    try:
        errors: list[str] = []
        with chromium(issue, args.issue.parent) as press:
            try:
                html = compose(issue, press)
            except OversizedBlock as exc:
                errors.append(str(exc))
                html = [proof(issue)]
            pdf, pages = press.print_pages(html)
        # Keep each run separate. A failed rerun cannot replace an archived edition.
        args.output.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(dir=args.output, prefix=f"{issue.number:03}-"))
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
                write_report(folder, issue.number, results, warnings, errors)
            except OSError as exc:
                if ready.exists():
                    ready.replace(draft)
                errors.append(f"Could not publish issue ({type(exc).__name__})")
        if errors:
            write_report(folder, issue.number, results, warnings, errors)
            print(f"Draft: {draft}", *errors, sep="\n", file=sys.stderr)
            return 1
        for warning in warnings:
            print(f"Warning: {warning}", file=sys.stderr)
        print(f"Issue {issue.number:03}: {len(pages)} pages, PDF ready at {ready}")
        return 0
    except (OSError, BrowserError, ValueError) as exc:
        print(f"Layout failed ({type(exc).__name__}). No PDF released.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
