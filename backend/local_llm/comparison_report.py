"""Separate blind reading, an explainable decision trail and aggregate diagnostics."""

from html import escape
from pathlib import Path
from statistics import median
from typing import Any

from . import writing
from .editorial import MARKER, TASKS, Outcome, Steps, evidence, problems
from .metrics import Measurements
from .review import sheet

STAGES = {
    "direct": "Один запрос",
    "facts": "Отбор цитат",
    "draft": "Черновик",
    "check": "Проверка",
    "edit": "Правка",
    "recheck": "Повторная проверка",
}
STATUS = {
    "accepted": "Принято сразу",
    "edited": "После правки",
    "skipped": "Нет опоры",
    "rejected": "Отклонено",
    "invalid": "Ошибка формата",
}
VERDICT = {"accept": "Принять", "revise": "Исправить", "reject": "Отклонить"}
Batches = dict[str, Steps]
Results = dict[str, Outcome]


def check_templates() -> None:
    for name in ("review.html", "audit.html"):
        try:
            if "@@CASES@@" not in Path(__file__).with_name(name).read_text(encoding="utf-8"):
                raise ValueError
        except (OSError, ValueError):
            raise ValueError(f"Missing or invalid template {name}. Rebuild the image.") from None


def blind(steps: Batches, results: Results, order: dict[str, list[str]]) -> str:
    outputs = {
        "direct": {key: steps[key]["direct"].output for key in results},
        "reviewed": {key: result.output for key, result in results.items()},
    }
    names = {"direct": STAGES["direct"], "reviewed": "С проверкой"}
    return sheet(TASKS, outputs, order, names, "editorial")


def _diagnostics(key: str, output: dict[str, Any]) -> list[str]:
    flags = writing.flags(key, output)
    if "marker" not in flags and MARKER.search(output["title"] + " " + output["body"]):
        flags.append("marker")
    return [writing.LABELS[code] for code in flags]


def _article(output: dict[str, Any]) -> str:
    if output.get("action") == "skip":
        return "<p>Пропустить материал.</p>"
    links = ", ".join(str(i) for i in output.get("used", output.get("sources", [])))
    return (
        f"<h3>{escape(output['title'])}</h3><p>{escape(output['body'])}</p>"
        f"<small>Опора · {escape(links)}</small>"
    )


def audit(steps: Batches, results: Results) -> str:
    sections = []
    for task in TASKS:
        key, story, quotes = task.key, task.story, evidence(task)
        assert story is not None
        batch, outcome = steps[key], results[key]
        selection = batch["facts"].output
        chosen = selection["facts"] if selection else []
        fragments = []
        for letter, (number, sentence) in quotes.items():
            selected = letter in chosen and not MARKER.search(sentence)
            label = f"{letter} · № {number}"
            mark = " class=chosen" if selected else ""
            fragments.append(f"<li{mark}><b>{label}</b> {escape(sentence)}</li>")
        calls = []
        for phase, name in STAGES.items():
            if phase not in batch:
                continue
            answer = batch[phase]
            value = answer.output
            calls.append(f"<h4>{name} <small>{answer.seconds:.1f} с</small></h4>")
            if value is None:
                calls.append(f"<p>Ошибка · {escape(answer.error or 'format')}</p>")
            elif phase == "facts":
                calls.append(f"<p>{escape(', '.join(chosen)) or 'Фразы не выбраны.'}</p>")
            elif phase in ("check", "recheck"):
                calls.append(f"<p><b>{VERDICT[value['verdict']]}</b> {escape(value['note'])}</p>")
            else:
                calls.append(_article(value))
                notes = problems(value, quotes) if phase != "direct" else _diagnostics(key, value)
                if notes:
                    calls.append("<p>Автопроверка · " + escape(" · ".join(notes)) + "</p>")
        final = outcome.output
        links = ", ".join(map(str, final["sources"])) if final else ""
        summary_line = STATUS[outcome.status] + (f" · источники {links}" if links else "")
        sections.append(f"""<section>
          <h2>{key[-2:]} · {story.languages.upper()} <span>{summary_line}</span></h2>
          <ul>{"".join(fragments)}</ul>
          <p>Ориентир для чтения · {escape(story.check)}</p>
          <details><summary>Все запросы и замечания</summary>{"".join(calls)}</details>
        </section>""")
    template = Path(__file__).with_name("audit.html").read_text(encoding="utf-8")
    return template.replace("@@CASES@@", "\n".join(sections))


def _counts(outputs: dict[str, dict[str, Any] | None], expected: set[str]) -> str:
    skipped = {k for k, v in outputs.items() if v and v["action"] == "skip"}
    written = {k for k, v in outputs.items() if v and v["action"] == "write"}
    flagged = sum(bool(v and _diagnostics(k, v)) for k, v in outputs.items())
    errors = len(outputs) - len(written) - len(skipped)
    return (
        f"{len(written - expected)}/{len(outputs) - len(expected)} | "
        f"{len(skipped & expected)}/{len(expected)} | {len(skipped - expected)} | "
        f"{len(written & expected)} | {flagged} | {errors}"
    )


def summary(
    steps: Batches,
    results: Results,
    stats: Measurements,
    starts: list[float],
    baseline: str | None,
    version: str,
) -> str:
    known = {t.key for t in writing.TASKS}
    deferred = {t.key for t in TASKS if t.story and t.story.defer}
    keys = list(results)
    calls = [(key, phase, a) for key in keys for phase, a in steps[key].items()]
    measured = [(p, a) for k, p, a in calls if not (baseline and k in known and p == "direct")]
    count = len(TASKS) if len(keys) > 2 else 2
    lines = [
        "# Один запрос и редакционная проверка",
        f"Qwen3.5 4B · Q3_K_S · llama.cpp {version} · 3 потока · контекст 2048 · пакет 128",
        f"Завершено {len(keys)}/{count} пар. Новых запросов {len(measured)}. "
        f"Время этих запросов {sum(a.seconds for _, a in measured) / 60:.1f} мин.",
        (
            f"Контроль из `{baseline}` · {len(calls) - len(measured)}. "
            "Время этих ответов исключено."
            if baseline
            else "Все контрольные ответы получены в этой серии."
        ),
        "Обе версии опираются на одни материалы. Одна и та же модель проверяет текст "
        "в отдельном запросе. Сначала откройте blind.html, затем audit.html."
        if count == len(TASKS)
        else "Проба. Оба HTML-файла появятся по завершении всей серии.",
        "## Отказы и ошибки",
        "Готовность заметки оценивает читатель. Написанный текст может содержать ошибки. "
        "Сигнал означает повод проверить ссылку, единицу, имя, метрику или служебную метку.",
        "| Серия | Метод | Написано по подтверждённым | Верно пропущено | Ложных отказов | "
        "Написано по слухам | С сигналами | Ошибок формата |\n"
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    rows = []
    for label, group in (("18 знакомых", known), ("6 новых", set(keys) - known)):
        selected = [k for k in keys if k in group]
        if not selected:
            continue
        direct = {k: steps[k]["direct"].output for k in selected}
        reviewed = {k: results[k].output for k in selected}
        for name, outputs in (("Один запрос", direct), ("С проверкой", reviewed)):
            rows.append(
                f"| {label if count > 2 else 'Проба'} | {name} | "
                f"{_counts(outputs, deferred.intersection(selected))} |"
            )
    lines[-1] += "\n" + "\n".join(rows)
    lines += [
        " · ".join(
            f"{name} {sum(v.status == code for v in results.values())}"
            for code, name in STATUS.items()
        ),
        "## Время новых запросов",
        "| Шаг | Вызовов | Всего, мин | Медиана, с |\n|---|---:|---:|---:|",
    ]
    for p, label in STAGES.items():
        durations = [a.seconds for phase, a in measured if p == phase]
        if durations:
            lines[-1] += (
                f"\n| {label} | {len(durations)} | {sum(durations) / 60:.1f} "
                f"| {median(durations):.1f} |"
            )
    reviewed_s = [sum(a.seconds for p, a in steps[k].items() if p != "direct") for k in keys]
    control_s = [steps[k]["direct"].seconds for k in keys]
    lines += [
        "## Сравнение на одних и тех же сюжетах",
        "Здесь учтено исходное время контрольных ответов, включая сохранённые ранее. "
        "Время отказов входит в расчёт.",
        "| Метод | Все сюжеты | Медиана на сюжет |\n|---|---:|---:|\n"
        f"| Один запрос | {sum(control_s) / 60:.1f} мин | {median(control_s):.1f} с |\n"
        f"| С проверкой | {sum(reviewed_s) / 60:.1f} мин | {median(reviewed_s):.1f} с |",
        f"Загрузки модели · {sum(starts):.1f} с. Перерывы и незавершённые попытки не учитываются.",
        "## Ресурсы",
        f"Пик RSS сервера · {stats.peak_rss_mib or '—'} МиБ. "
        f"Минимум доступной памяти · {stats.min_available_mib or '—'} МиБ. "
        f"Пик температуры · {stats.max_temp_c or '—'} °C. "
        f"Выгружено страниц · {stats.swap_pages if stats.swap_pages is not None else '—'}.",
        "## Решение изменилось",
    ]
    changes = []
    for key in keys:
        before, after = steps[key]["direct"].output, results[key].output
        if before and after and before["action"] != after["action"]:
            action = "отказ → заметка" if after["action"] == "write" else "заметка → отказ"
            target = "пропустить" if key in deferred else "написать"
            changes.append(f"- {key} · {action} · по заданию {target}")
    lines.append("\n".join(changes) or "Совпадение решений во всех парах с корректным форматом.")
    lines.append("## Диагностика по сюжетам")
    warnings = []
    for key in keys:
        for phase, answer in steps[key].items():
            if answer.error:
                warnings.append(f"- {key} · {STAGES[phase]} · {answer.error}")
        for method, output in (
            ("Один запрос", steps[key]["direct"].output),
            ("С проверкой", results[key].output),
        ):
            if output and (notes := _diagnostics(key, output)):
                warnings.append(f"- {key} · {method} · {', '.join(notes)}")
    lines.append("\n".join(warnings) or "Нет автоматических сигналов.")
    return "\n\n".join(lines) + "\n"
