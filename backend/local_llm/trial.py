"""Sequential trials with atomic, configuration-bound checkpoints."""

import fcntl
import hashlib
import json
import logging
import os
import secrets
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from . import engine, writing
from .cases import Task
from .engine import Answer
from .guard import MemoryGuard
from .metrics import Measurements
from .models import Model, catalogue, verify
from .report import TASKS, Answers, remaining, summary, total_remaining
from .review import review

log = logging.getLogger("llm")
VERSION = "v1.2.0 (7b923e60a)"
# Use the original identity only for these exact, reviewed revisions. Monitoring
# and the Qwen3.5 4B memory limit leave prompts and inference settings unchanged.
CLASSIC_ORIGINAL = "02465cfa09bb35b6698fe3c34d730f975e95a594b080a8e2b85bc17a60dc1f48"
WRITING_ORIGINAL = "2387f9a7592b1dbdde77ce2fe16ea23be9d5fc73e52781e7bc8c5aadb7d85d3f"
COMPATIBLE_WORKLOADS = {
    "bf9103fb8f59940e2b961565e573167bfc0679de8d08d40f1062194a5594af0f": CLASSIC_ORIGINAL,
    "25830f41b8035e3c85f9a4cf4de6d8b845fa1c6069f14f2590fede57d4f34bab": WRITING_ORIGINAL,
    # Longer HTTP timeout only on editorial requests. Originals still use 480 s.
    "5e1d923a537977be88341d5fb0666c07184b222e1ce566e95832d8b51e2d574d": CLASSIC_ORIGINAL,
    "6dc308695557f4b02a8ae1a26cecfdb1da1744968c5d800c8ff4a23b157775ee": WRITING_ORIGINAL,
}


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
    if tmp.is_symlink() or path.is_symlink():
        raise ValueError("A trial file cannot be a symbolic link.")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(value)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def configuration(threads: int, context: int, suite: str) -> dict[str, Any]:
    fingerprint = hashlib.sha256()
    inputs = ["cases.py", "engine.py"]
    if suite in ("writing", "editorial", "factcheck"):
        inputs.extend(["writing.py", "guard.py"])
    if suite in ("editorial", "factcheck"):
        inputs.append("editorial.py")
    if suite == "factcheck":
        inputs.append("factcheck.py")
    for name in inputs:
        fingerprint.update(Path(__file__).with_name(name).read_bytes())
    digest = fingerprint.hexdigest()
    config: dict[str, Any] = {
        "version": VERSION,
        "threads": threads,
        "context": context,
        "models": {m.key: asdict(m) for m in catalogue(suite)},
        "workload": COMPATIBLE_WORKLOADS.get(digest, digest),
    }
    if suite in ("writing", "editorial", "factcheck"):
        config.update(suite=suite, ubatch=128)
    return config


@contextmanager
def model_session(
    weights: Path,
    model: Model,
    threads: int,
    context: int,
    stats: Measurements,
    starts: list[float],
    guard: MemoryGuard | None,
) -> Iterator[Callable[[Task, str], Answer]]:
    """Verify once and keep exactly one model resident across stateless requests."""
    key = model.key
    stats.begin_pass()
    with stats.watch(f"{key} · verifying GGUF"):
        path = verify(weights, model)
    log.info("%s · SHA-256 OK · loading model", key)
    start = time.monotonic()
    with ExitStack() as active:
        with stats.watch(f"{key} · loading model"):
            pid = active.enter_context(engine.server(path, threads, context, guard=guard))
        seconds = time.monotonic() - start
        starts.append(round(seconds, 3))
        log.info("%s · ready in %.1fs", key, seconds)

        def generate(task: Task, phase: str) -> Answer:
            log.info("%s · started", phase)
            with stats.watch(phase, pid):
                answer = engine.generate(task)
            if guard and guard.peak_mib:
                stats.peak_rss_mib = max(stats.peak_rss_mib or 0, guard.peak_mib)
            return answer

        yield generate
    log.info("%s · model unloaded", key)


@dataclass
class Checkpoint:
    config: dict[str, Any]
    answers: Answers
    measurements: dict[str, Measurements]
    starts: dict[str, list[float]]
    order: dict[str, list[str]]

    @classmethod
    def open(cls, folder: Path, threads: int, context: int, suite: str = "classic") -> "Checkpoint":
        if suite not in ("classic", "writing"):
            raise ValueError("Not a single-request trial.")
        tasks = writing.TASKS if suite == "writing" else TASKS
        config = configuration(threads, context, suite)
        keys = list(config["models"])
        path = folder / "checkpoint.json"
        if not path.exists():
            if (folder / "blind.html").exists() or (folder / "report.md").exists():
                raise ValueError("Missing checkpoint for an existing report. Use another --name.")
            rng = secrets.SystemRandom()
            return cls(
                config,
                {key: {} for key in keys},
                {key: Measurements() for key in keys},
                {key: [] for key in keys},
                {t.key: rng.sample(keys, len(keys)) for t in tasks if t.story},
            )
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["config"] != config or set(data["answers"]) != set(keys):
                raise ValueError
            answers = {
                key: {name: Answer(**answer) for name, answer in data["answers"][key].items()}
                for key in keys
            }
            stats = {key: Measurements(**data["measurements"][key]) for key in keys}
            known = {task.key for task in tasks}
            if any(set(batch) - known for batch in answers.values()):
                raise ValueError
            for task in tasks:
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
        suite = self.config.get("suite", "classic")
        tasks = writing.TASKS if suite == "writing" else TASKS
        _save(
            folder / "report.md",
            summary(
                self.answers,
                self.measurements,
                self.starts,
                self.config["threads"],
                self.config["context"],
                VERSION,
                suite=suite,
            ),
        )
        if all(len(batch) == len(tasks) for batch in self.answers.values()):
            _save(folder / "blind.html", review(self.answers, self.order, suite=suite))


def run(
    stage: str,
    weights: Path,
    folder: Path,
    *,
    threads: int = 3,
    context: int = 2048,
    only: str | None = None,
    suite: str = "classic",
    baseline: str | None = None,
) -> int:
    models = catalogue(suite)
    if only is not None and only not in {m.key for m in models}:
        raise ValueError("Model is outside the selected suite.")
    if suite in ("writing", "editorial", "factcheck") and (threads, context) != (3, 2048):
        raise ValueError("Writing requires 3 threads and a 2048-token context.")
    if folder.is_symlink():
        raise ValueError("A series directory cannot be a symbolic link.")
    if suite in ("editorial", "factcheck"):
        from .comparison import compare

        return compare(stage, weights, folder, baseline, suite=suite)
    if baseline is not None or folder.name.startswith(("editorial-", "factcheck-")):
        raise ValueError("Use --suite editorial or factcheck for paired trials.")
    folder.mkdir(parents=True, exist_ok=True)
    state = Checkpoint.open(folder, threads, context, suite)
    if suite == "writing":
        tasks = writing.PROBE if stage == "probe" else writing.TASKS
    else:
        tasks = TASKS[:2] if stage == "probe" else TASKS
    failures = 0
    for index, model in enumerate(models, 1):
        key = model.key
        if only and key != only:
            continue
        saved = state.answers[key]
        stats = state.measurements[key]
        todo = [t for t in tasks if t.key not in saved]
        log.info(
            "[%d/%d] %s · %d/%d saved · %d left",
            index,
            len(models),
            key,
            len(tasks) - len(todo),
            len(tasks),
            len(todo),
        )
        if todo:
            guard = MemoryGuard(folder, key) if suite == "writing" else None
            with model_session(
                weights, model, threads, context, stats, state.starts[key], guard
            ) as generate:
                for i, task in enumerate(todo, len(tasks) - len(todo) + 1):
                    phase = f"{key} · {i:02}/{len(tasks)} · {task.key}"
                    answer = generate(task, phase)
                    saved[task.key] = answer
                    state.save(folder)
                    if (i % 5 == 0 or i == 2) and (eta := remaining(saved, suite)) is not None:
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
        failures += sum(saved[t.key].error is not None for t in tasks)
        state.reports(folder)
        eta = remaining(saved, suite)
        if eta is not None:
            log.info("%s · full trial ETA %.1f min remaining", key, eta / 60)
    total = total_remaining(state.answers, suite)
    if total and not only:
        log.info("Full trial ETA · about %.0f min remaining for all three models", total / 60)
    return failures
