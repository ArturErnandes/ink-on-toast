"""Console logging shared by the newspaper services."""

import logging
import sys


def setup_logging(*, stderr_only: bool = False) -> None:
    """Keep stdout free for commands that produce machine-readable output."""
    root = logging.getLogger()

    if root.handlers:
        return

    root.setLevel(logging.INFO)

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)s | file: %(name)s | func: %(funcName)s | %(message)s",
        datefmt="%d-%m-%Y %H:%M:%S",
    )

    if not stderr_only:
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(formatter)
        stream_handler.setLevel(logging.INFO)
        stream_handler.addFilter(lambda record: record.levelno < logging.WARNING)
        root.addHandler(stream_handler)

    error_handler = logging.StreamHandler(sys.stderr)
    error_handler.setFormatter(formatter)
    error_handler.setLevel(logging.INFO if stderr_only else logging.WARNING)
    root.addHandler(error_handler)


def get_logger(name: str) -> logging.Logger:
    setup_logging()
    return logging.getLogger(name)
