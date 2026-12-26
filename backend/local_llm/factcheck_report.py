"""Paired decisions on identical drafts. Keep historical time and failures separate."""

from statistics import median

from . import factcheck
from .comparison_report import REVIEWERS, STAGES, STATUS, Batches, Results
from .editorial import Outcome
from .metrics import Measurements

DEFER = {t.key for t in factcheck.TASKS if t.story and t.story.defer}


def _action(result: Outcome) -> str:
    return result.output["action"] if result.output else "invalid"


def _row(label: str, keys: list[str], method: str, results: Results) -> str:
    confirmed = [k for k in keys if k not in DEFER]
    rumors = [k for k in keys if k in DEFER]
    actions = {k: _action(results[k]) for k in keys}
    written = sum(actions[k] == "write" for k in confirmed)
    missed = sum(actions[k] in ("skip", "hold") for k in confirmed)
    return (
        f"| {label} | {method} | {written}/{len(confirmed)} | {missed} | "
        f"{sum(actions[k] == 'hold' for k in confirmed)} | "
        f"{sum(actions[k] == 'skip' for k in rumors)}/{len(rumors)} | "
        f"{sum(actions[k] == 'write' for k in rumors)} | "
        f"{sum(v == 'invalid' for v in actions.values())} |"
    )


def factcheck_summary(
    steps: Batches,
    controls: Results,
    results: Results,
    stats: Measurements,
    starts: list[float],
    baseline: str | None,
    version: str,
) -> str:
    full = len(results) == len(factcheck.TASKS)
    total = len(factcheck.TASKS if full else factcheck.PROBE)
    calls = [(k, p, a) for k in results for p, a in steps[k].items()]
    fresh = [(p, a) for k, p, a in calls if factcheck.measured(k, p)]
    failures = [(k, p, a.error) for k, p, a in calls if a.error]
    new_errors = sum(factcheck.measured(k, p) for k, p, _ in failures)
    lines = [
        "# Проверка одного черновика двумя способами",
        f"Qwen3.5 4B · Q3_K_S · llama.cpp {version} · 3 потока · контекст 2048 · пакет 128",
        f"Завершено {len(results)}/{total} пар. Новых запросов {len(fresh)}. "
        f"Время этих запросов {sum(a.seconds for _, a in fresh) / 60:.1f} мин. "
        f"Исключено запросов из «{baseline}» · {len(calls) - len(fresh)}.",
        "Сначала оцени варианты в blind.html, затем открой audit.html."
        if full
        else "Проба. Оба HTML появятся после полной серии.",
        "## Решения",
        "В обоих вариантах совпадают отбор цитат и черновик. "
        "Пропуски подтверждённых включают отложенные тексты. Ошибки формата учтены отдельно. "
        "Написанные заметки требуют оценки читателя.",
        "| Серия | Метод | Написано по подтверждённым | Пропущено подтверждённых | "
        "Из них отложено | Верно пропущено | Написано по слухам | Ошибок формата |\n"
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for label, old in (("24 знакомых", True), ("8 новых", False)):
        keys = [k for k in results if (k in factcheck.REUSED) == old]
        if keys:
            for method, outcomes in (("legacy", controls), ("claims", results)):
                lines[-1] += "\n" + _row(
                    label if full else "Проба", keys, REVIEWERS[method], outcomes
                )
    if full:
        lines.append(
            "Цель на знакомых сюжетах — минимум 8 из 18 подтверждённых заметок готовы "
            "или требуют лёгкой правки. Допустимо до трёх пропусков подтверждённых. "
            "Критические ошибки в текстах, выпуск слухов и ошибки формата недопустимы. "
            "Качество и критические ошибки оцениваются вручную. Новые пары оцениваются отдельно."
        )
    lines += [
        "## Где решения разошлись",
        "Слева общая проверка, справа проверка по фразам.",
    ]
    changes = []
    for key, current in results.items():
        previous = controls[key]
        if previous.status != current.status or previous.output != current.output:
            group = "слух или отзыв" if key in DEFER else "подтверждено"
            changes.append(
                f"- {key} · {group} · {STATUS[previous.status]} → {STATUS[current.status]}"
            )
    lines.append("\n".join(changes) or "Решения и тексты совпали.")
    lines += [
        "## Формат",
        f"Ошибок формата в сохранённой проверке · {len(failures) - new_errors}. "
        f"Ошибок формата в новых запросах · {new_errors}.",
    ]
    if failures:
        lines.append(
            "\n".join(
                f"- {key} · {STAGES[phase]} · {error} · "
                + ("новый запрос" if factcheck.measured(key, phase) else "из предыдущей серии")
                for key, phase, error in failures
            )
        )
    lines += [
        "## Время новых запросов",
        "| Шаг | Вызовов | Всего, мин | Медиана, с |\n|---|---:|---:|---:|",
    ]
    for name, caption in STAGES.items():
        durations = [a.seconds for phase, a in fresh if phase == name]
        if durations:
            lines[-1] += (
                f"\n| {caption} | {len(durations)} | {sum(durations) / 60:.1f} "
                f"| {median(durations):.1f} |"
            )
    lines += [
        "## Время на одинаковых сюжетах",
        "Здесь учтены и сохранённые замеры. Время отбора и черновика показано один раз. "
        "Для оценки полного времени к общему этапу прибавь один из вариантов проверки.",
        "| Этап | Всего, мин | Медиана на сюжет, с |\n|---|---:|---:|",
    ]
    for title, names in (
        ("Отбор и черновик", ("facts", "draft")),
        (REVIEWERS["legacy"], ("check", "edit", "recheck")),
        (REVIEWERS["claims"], factcheck.NEW_PHASES),
    ):
        times = [sum(a.seconds for p, a in steps[k].items() if p in names) for k in results]
        lines[-1] += f"\n| {title} | {sum(times) / 60:.1f} | {median(times):.1f} |"
    lines.append(
        f"Загрузок модели · {len(starts)} за {sum(starts):.1f} с. "
        f"Пик RSS · {stats.peak_rss_mib or '—'} МиБ. "
        f"Минимум доступной памяти · {stats.min_available_mib or '—'} МиБ. "
        f"Максимальная температура · {stats.max_temp_c or '—'} °C."
    )
    return "\n\n".join(lines) + "\n"
