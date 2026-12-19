"""Sequential trials with atomic, configuration-bound checkpoints."""

import fcntl
import hashlib
import json
import logging
import os
import secrets
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from . import engine
from .engine import Answer
from .metrics import Measurements
from .models import MODELS, verify
from .report import TASKS, Answers, remaining, summary, total_remaining
from .review import review

log = logging.getLogger("llm")
VERSION = "v1.2.0 (7b923e60a)"


@contextmanager
def exclusive(directory: Path) -> Iterator[None]:
    with (directory / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("A model trial is already running.") from None
        yield


def _save(path: Path, value: str) -> None:
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(value)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


@dataclass
class Checkpoint:
    config: dict[str, Any]
    answers: Answers
    measurements: dict[str, Measurements]
    starts: dict[str, list[float]]
    order: dict[str, list[str]]

    @classmethod
    def open(cls, folder: Path, threads: int, context: int) -> "Checkpoint":
        fingerprint = hashlib.sha256()
        for name in ("cases.py", "engine.py"):
            fingerprint.update(Path(__file__).with_name(name).read_bytes())
        config = {
            "version": VERSION,
            "threads": threads,
            "context": context,
            "models": {m.key: asdict(m) for m in MODELS},
            "workload": fingerprint.hexdigest(),
        }
        keys = [m.key for m in MODELS]
        path = folder / "checkpoint.json"
        if not path.exists():
            rng = secrets.SystemRandom()
            return cls(
                config,
                {key: {} for key in keys},
                {key: Measurements() for key in keys},
                {key: [] for key in keys},
                {t.key: rng.sample(keys, len(keys)) for t in TASKS if t.story},
            )
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["config"] != config:
                raise ValueError
            answers = {
                key: {name: Answer(**answer) for name, answer in data["answers"][key].items()}
                for key in keys
            }
            stats = {key: Measurements(**data["measurements"][key]) for key in keys}
            for task in TASKS:
                if task.story and sorted(data["order"][task.key]) != sorted(keys):
                    raise ValueError
                for key in keys:
                    answer = answers[key].get(task.key)
                    if answer and answer.output is not None:
                        task.checked(answer.output)
            return cls(config, answers, stats, data["starts"], data["order"])
        except (KeyError, TypeError, ValueError, AttributeError):
            raise ValueError(
                "Damaged or incompatible checkpoint. Use a different --name."
            ) from None

    def save(self, folder: Path) -> None:
        _save(
            folder / "checkpoint.json",
            json.dumps(asdict(self), ensure_ascii=False, allow_nan=False),
        )

    def reports(self, folder: Path) -> None:
        _save(
            folder / "report.md",
            summary(
                self.answers,
                self.measurements,
                self.starts,
                self.config["threads"],
                self.config["context"],
                VERSION,
            ),
        )
        if all(len(batch) == len(TASKS) for batch in self.answers.values()):
            _save(folder / "blind.html", review(self.answers, self.order))


def run(
    stage: str,
    weights: Path,
    folder: Path,
    *,
    threads: int = 3,
    context: int = 2048,
    only: str | None = None,
) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    state = Checkpoint.open(folder, threads, context)
    tasks = TASKS[:2] if stage == "probe" else TASKS
    failures = 0
    for index, model in enumerate(MODELS, 1):
        key = model.key
        if only and key != only:
            continue
        saved = state.answers[key]
        stats = state.measurements[key]
        todo = [t for t in tasks if t.key not in saved]
        log.info(
            "[%d/%d] %s · %d/%d saved · %d left",
            index,
            len(MODELS),
            key,
            len(tasks) - len(todo),
            len(tasks),
            len(todo),
        )
        if todo:
            stats.begin_pass()
            with stats.watch(f"{key} · verifying GGUF"):
                path = verify(weights, model)
            log.info("%s · SHA-256 OK · loading model", key)
            start = time.monotonic()
            with ExitStack() as active:
                with stats.watch(f"{key} · loading model"):
                    pid = active.enter_context(engine.server(path, threads, context))
                seconds = time.monotonic() - start
                state.starts[key].append(round(seconds, 3))
                log.info("%s · ready in %.1fs", key, seconds)
                for i, task in enumerate(todo, len(tasks) - len(todo) + 1):
                    phase = f"{key} · {i:02}/{len(tasks)} · {task.key}"
                    log.info("%s · started", phase)
                    with stats.watch(phase, pid):
                        answer = engine.generate(task)
                    saved[task.key] = answer
                    state.save(folder)
                    if i % 5 == 0 and (eta := remaining(saved)) is not None:
                        log.info("%s · %.1f min remaining on this model", key, eta / 60)
                    level = logging.WARNING if answer.error else logging.INFO
                    log.log(
                        level,
                        "%s · %s · %.1fs · %d in / %d out · RSS %s MiB",
                        phase,
                        answer.error or "done",
                        answer.seconds,
                        answer.prompt_tokens,
                        answer.output_tokens,
                        stats.peak_rss_mib or "n/a",
                    )
            log.info("%s · model unloaded", key)
        failures += sum(saved[t.key].error is not None for t in tasks)
        state.reports(folder)
        eta = remaining(saved)
        if eta is not None:
            log.info("%s · full trial ETA %.1f min remaining", key, eta / 60)
    total = total_remaining(state.answers)
    if total and not only:
        log.info("Full trial ETA · about %.0f min remaining for all three models", total / 60)
    return failures
