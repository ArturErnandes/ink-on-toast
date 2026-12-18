import json
import subprocess
import sys
from pathlib import Path

EXAMPLE = Path("examples/002/issue.json")


def run_edition(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "backend.common.edition", *args],
        text=True,
        capture_output=True,
        check=False,
    )


def test_weekly_example_is_a_self_contained_issue() -> None:
    result = run_edition("validate", str(EXAMPLE))
    assert result.returncode == 0, result.stderr
    assert " | INFO | file: edition | func: main | " in result.stdout
    assert "002" in result.stdout
    assert "7 stories" in result.stdout
    assert not result.stderr


def test_invalid_input_does_not_echo_private_content(tmp_path: Path) -> None:
    path = tmp_path / "issue.json"
    path.write_text('{"schema_version": "1.0", "private_instruction": "личный текст"}')
    result = run_edition("validate", str(path))
    assert result.returncode == 1
    assert not result.stdout
    assert " | ERROR | file: edition | " in result.stderr
    assert "private_instruction" in result.stderr
    assert "личный текст" not in result.stderr
    assert "Traceback" not in result.stderr


def test_unknown_block_type_does_not_leak_its_value(tmp_path: Path) -> None:
    path = tmp_path / "issue.json"
    raw = json.loads(EXAMPLE.read_bytes())
    raw["stories"]["agents"]["blocks"][0]["type"] = "личный текст"
    path.write_text(json.dumps(raw))
    result = run_edition("validate", str(path))
    assert result.returncode == 1
    assert "stories.agents.blocks.0" in result.stderr
    assert "личный текст" not in result.stderr


def test_missing_issue_reports_file_error(tmp_path: Path) -> None:
    result = run_edition("validate", str(tmp_path / "absent.json"))
    assert result.returncode == 1
    assert "absent.json" in result.stderr
    assert "Traceback" not in result.stderr


def test_published_schema_matches_the_export() -> None:
    result = run_edition("schema")
    assert result.returncode == 0, result.stderr
    published = Path("schemas/issue.schema.json").read_text(encoding="utf-8")
    assert json.loads(result.stdout) == json.loads(published)
