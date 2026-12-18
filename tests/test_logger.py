import re
import subprocess
import sys


def test_repeated_setup_routes_each_message_once() -> None:
    # Start with a clean root logger, independent of pytest's capture handlers.
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
from backend.common.logger import get_logger, setup_logging

def report():
    get_logger("layout").debug("ignored")
    setup_logging()
    get_logger("layout").info("Issue %03d", 2)
    get_logger("edition").warning("Missing source")

report()
""",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    date = r"\d{2}-\d{2}-\d{4} \d{2}:\d{2}:\d{2}"
    assert re.fullmatch(
        date + r" \| INFO \| file: layout \| func: report \| Issue 002\n", result.stdout
    )
    assert re.fullmatch(
        date + r" \| WARNING \| file: edition \| func: report \| Missing source\n", result.stderr
    )
