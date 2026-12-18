"""The offline entry point consumes only a published layout directory."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from printing import __main__ as cli
from printing.spool import CupsQueue

from .fixtures import VirtualCups, layout


def run_print(*args: object) -> subprocess.CompletedProcess[str]:
    # Deliberately omit credentials and point CUPS at a nonexistent socket.
    return subprocess.run(
        [sys.executable, "-m", "printing", *map(str, args)],
        env={"PATH": os.environ["PATH"], "PYTHONPATH": "backend", "CUPS_SERVER": "/no.sock"},
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )


def test_default_is_an_offline_check_without_cups_or_database(tmp_path: Path) -> None:
    folder = layout(tmp_path)
    before = {f.name: f.read_bytes() for f in folder.iterdir()}
    result = run_print(folder)
    assert result.returncode == 0, result.stderr
    assert "Issue 006" in result.stdout and "2 pages" in result.stdout
    assert "dry run" in result.stdout.lower()
    assert "private note" not in result.stdout + result.stderr
    assert {f.name: f.read_bytes() for f in folder.iterdir()} == before


def test_archived_ready_report_can_still_be_checked(tmp_path: Path) -> None:
    path = layout(tmp_path) / "report.json"
    report = json.loads(path.read_bytes())
    del report["pdf_sha256"]
    path.write_text(json.dumps(report))
    result = run_print(tmp_path)
    assert result.returncode == 0, result.stderr


def test_changed_pdf_is_identified_even_if_the_size_and_page_count_match(tmp_path: Path) -> None:
    pdf = layout(tmp_path) / "issue.pdf"
    original = pdf.read_bytes()
    pdf.write_bytes(original.replace(b"/Producer", b"/Pr0ducer", 1))
    assert pdf.read_bytes() != original
    result = run_print(tmp_path)
    assert result.returncode == 1
    assert "checksum" in result.stderr.lower()


def test_pdf_markers_alone_are_not_enough(tmp_path: Path) -> None:
    pdf = layout(tmp_path) / "issue.pdf"
    pdf.write_bytes(b"%PDF-1.6\nprivate note\n%%EOF\n")
    path = tmp_path / "report.json"
    report = json.loads(path.read_bytes())
    report["pdf_sha256"] = hashlib.sha256(pdf.read_bytes()).hexdigest()
    path.write_text(json.dumps(report))
    result = run_print(tmp_path)
    assert result.returncode == 1
    assert "Invalid PDF" in result.stderr
    assert "private note" not in result.stderr and "Traceback" not in result.stderr


@pytest.mark.parametrize(
    "change",
    [
        {"number": True},
        {"number": 0},
        {"status": "draft"},
        {"errors": ["private note"]},
        {"pages": [{}]},
        {"pdf_sha256": "0" * 64},
    ],
)
def test_invalid_release_is_rejected_without_logging_content(
    tmp_path: Path, change: dict[str, object]
) -> None:
    path = layout(tmp_path) / "report.json"
    path.write_text(json.dumps({**json.loads(path.read_bytes()), **change}))
    result = run_print(tmp_path)
    assert result.returncode == 1
    assert " | ERROR | file: printing | " in result.stderr
    assert "private note" not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("pages,width", [(4, 595), (1, 612)])
def test_checks_page_limit_and_paper_size(tmp_path: Path, pages: int, width: int) -> None:
    result = run_print(layout(tmp_path, pages, width))
    assert result.returncode == 1
    assert "A4" in result.stderr


@pytest.mark.parametrize("filename", ["issue.pdf", "report.json"])
def test_missing_corrupt_or_linked_files_are_not_releases(tmp_path: Path, filename: str) -> None:
    path = layout(tmp_path) / filename
    other = path.rename(tmp_path / "draft")
    for mode in ("missing", "link", "broken"):
        if mode == "link":
            path.symlink_to(other)
        elif mode == "broken":
            path.unlink()
            path.write_bytes(b"private note")
        result = run_print(tmp_path)
        assert result.returncode == 1
        assert " | ERROR | file: printing | " in result.stderr
        assert "Traceback" not in result.stderr
        assert "private note" not in result.stdout + result.stderr


def test_submission_requires_both_explicit_switches(tmp_path: Path) -> None:
    folder = layout(tmp_path)
    blocked = run_print("--submit", folder)
    assert blocked.returncode == 1
    assert "PRINT_ENABLED" in blocked.stderr
    assert "CUPS" not in blocked.stderr and "POSTGRES" not in blocked.stderr
    assert run_print("--sub", folder).returncode == 2
    assert run_print("--status", "6", "--submit", folder).returncode == 2


def test_printer_probe_uses_only_the_configured_local_socket() -> None:
    probe = run_print("--printer-status")
    assert probe.returncode == 1 and "socket" in probe.stderr
    assert "Traceback" not in probe.stderr


def test_check_with_enabled_environment_still_does_not_send(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "printing", str(layout(tmp_path))],
        env={"PYTHONPATH": "backend", "PRINT_ENABLED": "1", "CUPS_SERVER": "/no.sock"},
        text=True,
        capture_output=True,
        timeout=10,
        check=True,
    )
    assert "dry run" in result.stdout.lower()


def test_submission_rejects_drafts_before_opening_cups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    folder = layout(tmp_path)
    (folder / "report.json").write_text('{"status":"draft","errors":["private note"]}')
    monkeypatch.setenv("PRINT_ENABLED", "1")
    monkeypatch.setattr(CupsQueue, "connect", lambda: pytest.fail("Unexpected CUPS connection"))
    assert cli.main(["--submit", str(folder)]) == 1
    assert "ready" in caplog.text and "private note" not in caplog.text


def test_cli_status_never_releases_or_resubmits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    server = VirtualCups()
    monkeypatch.setattr(CupsQueue, "connect", lambda: CupsQueue("EPSON_L18050", server))
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    assert cli.main(["--printer-status"]) == 0
    assert cli.main(["--status", "6"]) == 1
    assert "database" in caplog.text.lower()
    assert not server.jobs
    monkeypatch.setenv("PRINT_ENABLED", "1")
    assert cli.main(["--submit", str(layout(tmp_path))]) == 1
    assert not server.jobs
