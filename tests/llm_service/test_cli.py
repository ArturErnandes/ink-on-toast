import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_cannot_escape_results_folder_or_supply_arbitrary_model(tmp_path: Path) -> None:
    from local_llm.__main__ import main

    for options in (["--name", "../secret"], ["--model", "/private"], ["--threads", "0"]):
        with pytest.raises(SystemExit) as exc:
            main(["run", *options], weights=tmp_path, results=tmp_path)
        assert exc.value.code == 2
    assert not list(tmp_path.iterdir())


def test_missing_gguf_fails_without_fallback_or_secrets(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "local_llm", "probe"],
        text=True,
        cwd=tmp_path,
        env={
            **os.environ,
            "PYTHONPATH": str(Path("backend").resolve()),
            "TELEGRAM_BOT_TOKEN": "secret-test",
            "POSTGRES_PASSWORD": "private-test",
        },
        capture_output=True,
        check=False,
    )
    assert result.returncode == 1
    assert "GGUF" in result.stderr and "prepare" in result.stderr
    assert not result.stdout and "Traceback" not in result.stderr
    assert "secret-test" not in result.stderr and "private-test" not in result.stderr
