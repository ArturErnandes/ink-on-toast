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

from . import editorial, factcheck, writing
from .cases import Task
from .comparison_report import audit, blind, check_templates, summary
from .editorial import Outcome, Steps
from .engine import Answer
from .guard import MemoryGuard
from .metrics import Measurements
from .models import catalogue
from .trial import VERSION, Checkpoint, _save, configuration, model_session

log = logging.getLogger("llm")
METHODS = {"editorial": ["direct", "reviewed"], "factcheck": ["claims", "legacy"]}
# Seconds per call on the 4 GB Pi, adjusted as this trial produces measurements.
PRIOR = {"direct": 200, "facts": 135, "draft": 205, "check": 240, "edit": 320, "recheck": 240}
CLAIM_PRIOR = {"verify": 210, "repair": 300, "confirm": 210}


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


def _next(task: Task, steps: Steps, suite: str) -> Task | Outcome:
    if suite == "factcheck":
        return factcheck.advance(task, steps)
    return editorial.advance(task, steps) if "direct" in steps else task


def _phase(request: Task) -> str:
    key = request.key.split("-")[0]
    return "direct" if key == "story" else key


def _restore(task: Task, raw: dict[str, Any], imported: bool, suite: str) -> Steps:
    """Replay the decision tree to reject gaps, forged references and unreachable edits."""
    steps: Steps = {}
    if not isinstance(raw, dict):
        raise ValueError
    if imported and ("direct" not in raw or raw["direct"]["error"] is not None):
        raise ValueError
    while len(steps) < len(raw):
        request = _next(task, steps, suite)
        if isinstance(request, Outcome):
            raise ValueError
        key = _phase(request)
        answer = Answer(**raw[key])
        _validate(request, answer)
        steps[key] = answer
    if suite == "factcheck" and task in editorial.TASKS:
        _require_control(task, steps)
    return steps


def _require_control(task: Task, batch: Steps) -> None:
    """Format failures in the old reviewer are valid controls. Missing drafts are not."""
    outcome = editorial.advance(task, batch)
    if not isinstance(outcome, Outcome):
        raise ValueError
    if outcome.status != "skipped" and ("draft" not in batch or not batch["draft"].output):
        raise ValueError


def _editorial_controls(root: Path, source: str) -> dict[str, Steps]:
    """Read once without creating or updating anything in the previous series."""
    if not re.fullmatch(r"editorial-[a-z0-9_-]{1,38}", source):
        raise ValueError("Invalid editorial baseline name.")
    folder = root / source
    try:
        path = folder / "checkpoint.json"
        if folder.is_symlink() or path.is_symlink() or not path.is_file():
            raise ValueError
        raw = json.loads(path.read_text(encoding="utf-8"))
        config = configuration(3, 2048, "editorial")
        baseline = raw["config"]["baseline"]
        if baseline is not None and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", baseline):
            raise ValueError
        config["baseline"] = baseline
        old = Comparison._decode(raw, config)
        for task in editorial.TASKS:
            batch = old.steps[task.key]
            _require_control(task, batch)
            del batch["direct"]
        return old.steps
    except (OSError, KeyError, ValueError, TypeError, AttributeError, OverflowError):
        raise ValueError(
            "Baseline requires 24 complete controls from a compatible editorial series. "
            "Check --baseline and the original checkpoint on the Pi."
        ) from None


def check_control(root: Path, source: str) -> tuple[int, int]:
    """Count drafts and historical reviewer failures without starting a series."""
    controls = _editorial_controls(root, source)
    drafts = sum("draft" in batch for batch in controls.values())
    failures = sum(a.error is not None for batch in controls.values() for a in batch.values())
    return drafts, failures


@dataclass
class Comparison:
    config: dict[str, Any]
    steps: dict[str, Steps]
    order: dict[str, list[str]]
    measurements: Measurements
    starts: list[float]

    @classmethod
    def open(cls, folder: Path, baseline: str | None, *, suite: str = "editorial") -> "Comparison":
        if not folder.name.startswith(f"{suite}-") or folder.is_symlink():
            raise ValueError(f"Use a separate --name starting with {suite}-.")
        if baseline is not None and (
            baseline == folder.name or not re.fullmatch("[a-z0-9][a-z0-9_-]{0,47}", baseline)
        ):
            raise ValueError("Invalid baseline name.")
        if suite == "factcheck" and not (baseline or "").startswith("editorial-"):
            raise ValueError("Use --baseline with a complete editorial series.")
        config = configuration(3, 2048, suite)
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
            tasks = factcheck.TASKS if suite == "factcheck" else editorial.TASKS
            steps: dict[str, Steps] = {t.key: {} for t in tasks}
            if baseline and suite == "factcheck":
                steps.update(_editorial_controls(folder.parent, baseline))
            elif baseline:
                imported = _control(folder.parent / baseline, next(iter(config["models"])))
                for t in writing.TASKS:
                    steps[t.key] = {"direct": imported[t.key]}
            rng = secrets.SystemRandom()
            order = {t.key: rng.sample(METHODS[suite], 2) for t in tasks}
            result = cls(config, steps, order, Measurements(), [])
            folder.mkdir(parents=True, exist_ok=True)
            result.save(folder)
            return result
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return cls._decode(raw, config)
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            raise ValueError(
                "Damaged or incompatible comparison. Check --name and --baseline."
            ) from None

    @classmethod
    def _decode(cls, raw: dict[str, Any], config: dict[str, Any]) -> "Comparison":
        suite = config["suite"]
        tasks = factcheck.TASKS if suite == "factcheck" else editorial.TASKS
        known = {t.key for t in tasks}
        if raw["config"] != config or set(raw["steps"]) != known or set(raw["order"]) != known:
            raise ValueError
        if any(sorted(pair) != METHODS[suite] for pair in raw["order"].values()):
            raise ValueError
        imported = suite == "editorial" and bool(config["baseline"])
        restored = {
            t.key: _restore(t, raw["steps"][t.key], imported and t in writing.TASKS, suite)
            for t in tasks
        }
        stats = Measurements(**raw["measurements"])
        if not isinstance(raw["starts"], list) or any(
            not math.isfinite(n) or n < 0
            for n in [*raw["starts"], *vars(stats).values()]
            if n is not None
        ):
            raise ValueError
        return cls(config, restored, raw["order"], stats, raw["starts"])

    @property
    def tasks(self) -> list[Task]:
        return factcheck.TASKS if self.config["suite"] == "factcheck" else editorial.TASKS

    def finished(self) -> dict[str, Outcome]:
        return {
            t.key: result
            for t in self.tasks
            if isinstance(result := _next(t, self.steps[t.key], self.config["suite"]), Outcome)
        }

    def invalid(self, outcomes: dict[str, Outcome]) -> int:
        return sum(
            any(
                answer.error
                and (self.config["suite"] != "factcheck" or factcheck.measured(key, phase))
                for phase, answer in self.steps[key].items()
            )
            for key in outcomes
        )

    def eta(self) -> int:
        """Estimate pending requests. Allow for abstentions and at most one repair."""
        durations = {
            k: mean([prior, prior, *(b[k].seconds for b in self.steps.values() if k in b)])
            for k, prior in (PRIOR | CLAIM_PRIOR).items()
        }
        total = 0.0
        suite = self.config["suite"]
        for t in self.tasks:
            steps = self.steps[t.key]
            pending = _next(t, steps, suite)
            if isinstance(pending, Outcome):
                continue
            if suite == "editorial" and "direct" not in steps:
                total += durations["direct"]
            if "facts" not in steps:
                total += durations["facts"]
            write = 1.0 if "facts" in steps else 0.75
            if _phase(pending) not in factcheck.NEW_PHASES:
                repair = 1.0 if "check" in steps else 0.35
                total += write * sum(durations[k] for k in ("draft", "check") if k not in steps)
                total += (
                    write
                    * repair
                    * sum(durations[k] for k in ("edit", "recheck") if k not in steps)
                )
            if suite == "factcheck":
                if "verify" not in steps:
                    total += write * durations["verify"]
                fix = 1.0 if "verify" in steps else 0.25
                total += (
                    write * fix * sum(durations[k] for k in ("repair", "confirm") if k not in steps)
                )
        return round(total)

    def save(self, folder: Path) -> int:
        finished = self.finished()
        invalid = self.invalid(finished)
        progress = {"completed": len(finished), "invalid": invalid, "eta_s": self.eta()}
        _save(
            folder / "checkpoint.json",
            json.dumps({**asdict(self), "progress": progress}, ensure_ascii=False, allow_nan=False),
        )
        return progress["eta_s"]


def compare(
    stage: str, weights: Path, folder: Path, baseline: str | None, *, suite: str = "editorial"
) -> int:
    check_templates()
    state = Comparison.open(folder, baseline, suite=suite)
    (model,) = catalogue(suite)
    key = model.key
    finished = state.finished()
    probe = factcheck.PROBE if suite == "factcheck" else editorial.PROBE
    tasks = probe if stage == "probe" and len(finished) < len(state.tasks) else state.tasks
    todo = [t for t in tasks if t.key not in finished]
    count = len(tasks)
    log.info("[1/1] %s · %d/%d saved · %d left", key, count - len(todo), count, len(todo))
    if suite == "factcheck":
        log.info("%s · 24 controls reused from %s · 8 new pairs planned", key, baseline)
    elif baseline:
        log.info("%s · 18 direct answers reused from %s", key, baseline)
    if todo:
        with model_session(
            weights, model, 3, 2048, state.measurements, state.starts, MemoryGuard(folder, key)
        ) as generate:
            for i, task in enumerate(todo, count - len(todo) + 1):
                steps = state.steps[task.key]
                while not isinstance(request := _next(task, steps, suite), Outcome):
                    name = _phase(request)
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
    controls: dict[str, Outcome] | None = None
    if suite == "factcheck":
        from .factcheck_report import factcheck_summary

        controls = {}
        for task in tasks:
            control = editorial.advance(task, state.steps[task.key])
            assert isinstance(control, Outcome)
            controls[task.key] = control
        report = factcheck_summary(
            state.steps, controls, results, state.measurements, state.starts, baseline, VERSION
        )
    else:
        report = summary(state.steps, results, state.measurements, state.starts, baseline, VERSION)
    _save(folder / "report.md", report)
    if len(results) == len(state.tasks):
        _save(folder / "audit.html", audit(state.steps, results, controls))
        _save(folder / "blind.html", blind(state.steps, results, state.order, controls))
    return state.invalid(results)
