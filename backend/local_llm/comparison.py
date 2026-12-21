"""Run one guarded Qwen session. Checkpoint each request in the paired comparison."""

import json
import logging
import math
import re
import secrets
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean
from typing import Any

from . import writing
from .cases import Task
from .comparison_report import audit, blind, check_templates, summary
from .editorial import PROBE, TASKS, Outcome, Steps, advance
from .engine import Answer
from .guard import MemoryGuard
from .metrics import Measurements
from .models import catalogue
from .trial import VERSION, Checkpoint, _save, configuration, model_session

log = logging.getLogger("llm")
METHODS = ["direct", "reviewed"]
# Seconds per call on the 4 GB Pi, adjusted as this trial produces measurements.
PRIOR = {"direct": 200, "facts": 135, "draft": 205, "check": 240, "edit": 320, "recheck": 240}


def _validate(task: Task, answer: Answer) -> None:
    for value in (answer.seconds, answer.prompt_ms, answer.output_ms):
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError
    if type(answer.prompt_tokens) is not int or answer.prompt_tokens < 1:
        raise ValueError
    if type(answer.output_tokens) is not int or answer.output_tokens < 0:
        raise ValueError
    if answer.error is None:
        task.checked(answer.output)
    elif answer.output is not None or not re.fullmatch(r"[a-z_]{1,48}", answer.error):
        raise ValueError


def _control(folder: Path, key: str) -> dict[str, Answer]:
    """The writing directory is only read, once. Never open a partial control as a new run."""
    path = folder / "checkpoint.json"
    try:
        if folder.is_symlink() or path.is_symlink() or not path.is_file():
            raise ValueError
        original = Checkpoint.open(folder, 3, 2048, "writing")
        answers = original.answers[key]
        for task in writing.TASKS:
            answer = answers[task.key]
            _validate(task, answer)
            if answer.error is not None:
                raise ValueError
        return answers
    except (OSError, KeyError, ValueError, TypeError, OverflowError):
        raise ValueError(
            "Baseline requires 18 valid Qwen3.5 4B answers from a compatible writing trial. "
            "Check --baseline or omit it to generate all controls in a fresh series."
        ) from None


def _next(task: Task, steps: Steps) -> Task | Outcome:
    return advance(task, steps) if "direct" in steps else task


def _restore(task: Task, raw: dict[str, Any], imported: bool) -> Steps:
    """Replay the decision tree to reject gaps, forged references and unreachable edits."""
    steps: Steps = {}
    if imported and ("direct" not in raw or raw["direct"]["error"] is not None):
        raise ValueError
    while len(steps) < len(raw):
        request = _next(task, steps)
        if isinstance(request, Outcome):
            raise ValueError
        key = request.key.split("-")[0] if steps else "direct"
        answer = Answer(**raw[key])
        _validate(request, answer)
        steps[key] = answer
    return steps


@dataclass
class Comparison:
    config: dict[str, Any]
    steps: dict[str, Steps]
    order: dict[str, list[str]]
    measurements: Measurements
    starts: list[float]

    @classmethod
    def open(cls, folder: Path, baseline: str | None) -> "Comparison":
        config = configuration(3, 2048, "editorial")
        config["baseline"] = baseline
        path = folder / "checkpoint.json"
        if any(
            (folder / f).is_symlink()
            for f in ("checkpoint.json", "memory.csv", "blind.html", "report.md", "audit.html")
        ):
            raise ValueError("A trial file cannot be a symbolic link.")
        if not path.exists():
            if any(
                (folder / f).exists()
                for f in ("blind.html", "report.md", "audit.html", "memory.csv")
            ):
                raise ValueError(
                    "Missing checkpoint for an existing comparison. Use another --name."
                )
            imported = (
                _control(folder.parent / baseline, next(iter(config["models"]))) if baseline else {}
            )
            rng = secrets.SystemRandom()
            steps = {t.key: {"direct": imported[t.key]} if t.key in imported else {} for t in TASKS}
            order = {t.key: rng.sample(METHODS, 2) for t in TASKS}
            result = cls(config, steps, order, Measurements(), [])
            result.save(folder)
            return result
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            known = {t.key for t in TASKS}
            if raw["config"] != config or set(raw["steps"]) != known or set(raw["order"]) != known:
                raise ValueError
            if any(sorted(pair) != METHODS for pair in raw["order"].values()):
                raise ValueError
            restored = {
                task.key: _restore(
                    task, raw["steps"][task.key], bool(baseline) and task in writing.TASKS
                )
                for task in TASKS
            }
            stats = Measurements(**raw["measurements"])
            if not isinstance(raw["starts"], list) or any(
                not math.isfinite(n) or n < 0
                for n in [*raw["starts"], *vars(stats).values()]
                if n is not None
            ):
                raise ValueError
            return cls(config, restored, raw["order"], stats, raw["starts"])
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            raise ValueError(
                "Damaged or incompatible comparison. Check --name and --baseline."
            ) from None

    def finished(self) -> dict[str, Outcome]:
        return {
            t.key: result
            for t in TASKS
            if isinstance(result := _next(t, self.steps[t.key]), Outcome)
        }

    def eta(self) -> int:
        """Estimate pending requests. Allow for abstentions and at most one repair."""
        durations = {
            k: mean([prior, prior, *(b[k].seconds for b in self.steps.values() if k in b)])
            for k, prior in PRIOR.items()
        }
        total = 0.0
        for t in TASKS:
            steps = self.steps[t.key]
            pending = _next(t, steps)
            if isinstance(pending, Outcome):
                continue
            if "direct" not in steps:
                total += durations["direct"]
            if "facts" not in steps:
                total += durations["facts"]
            write = 1.0 if "facts" in steps else 0.75
            repair = 1.0 if "check" in steps else 0.35
            total += write * sum(durations[k] for k in ("draft", "check") if k not in steps)
            total += (
                write * repair * sum(durations[k] for k in ("edit", "recheck") if k not in steps)
            )
        return round(total)

    def save(self, folder: Path) -> int:
        finished = self.finished()
        invalid = sum(any(a.error for a in self.steps[key].values()) for key in finished)
        progress = {"completed": len(finished), "invalid": invalid, "eta_s": self.eta()}
        _save(
            folder / "checkpoint.json",
            json.dumps({**asdict(self), "progress": progress}, ensure_ascii=False, allow_nan=False),
        )
        return progress["eta_s"]


def compare(stage: str, weights: Path, folder: Path, baseline: str | None) -> int:
    check_templates()
    if not folder.name.startswith("editorial-") or folder.is_symlink():
        raise ValueError("Use a separate --name starting with editorial-.")
    if baseline is not None and (
        baseline == folder.name or not re.fullmatch("[a-z0-9][a-z0-9_-]{0,47}", baseline)
    ):
        raise ValueError("Invalid baseline name.")
    folder.mkdir(parents=True, exist_ok=True)
    state = Comparison.open(folder, baseline)
    (model,) = catalogue("editorial")
    key = model.key
    finished = state.finished()
    tasks = PROBE if stage == "probe" and len(finished) < len(TASKS) else TASKS
    todo = [t for t in tasks if t.key not in finished]
    count = len(tasks)
    log.info("[1/1] %s · %d/%d saved · %d left", key, count - len(todo), count, len(todo))
    if baseline:
        log.info("%s · 18 direct answers reused from %s", key, baseline)
    if todo:
        with model_session(
            weights, model, 3, 2048, state.measurements, state.starts, MemoryGuard(folder, key)
        ) as generate:
            for i, task in enumerate(todo, count - len(todo) + 1):
                steps = state.steps[task.key]
                while not isinstance(request := _next(task, steps), Outcome):
                    name = request.key.split("-")[0] if steps else "direct"
                    label = f"{key} · {i:02}/{count} · {name}-{task.key[-2:]}"
                    answer = generate(request, label)
                    steps[name] = answer
                    eta = state.save(folder)
                    log.log(
                        logging.WARNING if answer.error else logging.INFO,
                        "%s · saved %s · %.1fs · %d tokens in / %d out · ETA %.1f min",
                        label,
                        answer.error or "ok",
                        answer.seconds,
                        answer.prompt_tokens,
                        answer.output_tokens,
                        eta / 60,
                    )
                finished[task.key] = request
                log.info("%s · %02d/%d · %s · %s", key, i, count, task.key, request.status)
    results = {t.key: finished[t.key] for t in tasks}
    _save(
        folder / "report.md",
        summary(state.steps, results, state.measurements, state.starts, baseline, VERSION),
    )
    if len(results) == len(TASKS):
        _save(folder / "audit.html", audit(state.steps, results))
        _save(folder / "blind.html", blind(state.steps, results, state.order))
    return sum(any(a.error for a in state.steps[key].values()) for key in results)
