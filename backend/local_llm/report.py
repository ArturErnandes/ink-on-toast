"""Operational summary. Prose and manual judgements belong in the blind review."""

from collections import Counter
from statistics import mean

from .cases import RELEVANT, STORIES, workload
from .engine import Answer
from .metrics import Measurements
from .models import MODELS

TASKS = workload()
GROUPS = sum(bool(task.cards) for task in TASKS)
Answers = dict[str, dict[str, Answer]]


def remaining(answers: dict[str, Answer]) -> float | None:
    """Estimate from each type of request independently, excluding future restarts."""
    seconds = 0.0
    for prefix, count in (("rank-", GROUPS), ("story-", len(STORIES))):
        samples = [a.seconds for key, a in answers.items() if key.startswith(prefix)]
        if not samples:
            return None
        seconds += mean(samples) * (count - len(samples))
    return seconds


def total_remaining(answers: Answers) -> float | None:
    total = 0.0
    for batch in answers.values():
        estimate = remaining(batch)
        if estimate is None:
            return None
        total += estimate
    return total


def scenario(answers: dict[str, Answer], size: int) -> float | None:
    groups = [answers.get(t.key) for t in TASKS if t.cards][: size // 8]
    drafts = [
        a.seconds
        for k, a in answers.items()
        if k.startswith("story-") and a.output and a.output["action"] == "write"
    ]
    if not drafts or any(a is None or a.error for a in groups):
        return None
    return sum(a.seconds for a in groups if a) + 5 * mean(drafts)


def _rate(tokens: int, ms: float) -> str:
    return f"{1000 * tokens / ms:.2f}" if ms > 0 else "—"


def selection(answers: dict[str, Answer], size: int) -> tuple[int, int, int, int] | None:
    """Return accessible positives, selected positives, false positives and failed batches."""
    seen: set[str] = set()
    kept: set[str] = set()
    errors = 0
    for task in TASKS:
        if not task.cards:
            continue
        if task.key not in answers:
            return None
        seen.update(c.event for c in task.cards)
        output = answers[task.key].output
        if output is None:
            errors += 1
        else:
            kept.update(task.cards[i - 1].event for i in output["keep"])
        if len(seen) == size:
            return len(seen & RELEVANT), len(kept & RELEVANT), len(kept - RELEVANT), errors
    return None


def summary(
    answers: Answers,
    measurements: dict[str, Measurements],
    starts: dict[str, list[float]],
    threads: int,
    context: int,
    version: str,
) -> str:
    lines = [
        "# Локальная редакция · испытание",
        "",
        f"llama.cpp {version} · Q4_K_M · {threads} потока CPU · контекст {context} · один запрос",
        "",
        "Все сюжеты вымышлены. Для сравнения текстов откройте blind.html после полного прогона.",
        "",
        "| Модель | Запросов | Ошибки | Первый запуск, с | Запросы, мин | Осталось, мин "
        "| Вход, ток/с | Выход, ток/с |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    maximum = len(TASKS)
    total = total_remaining(answers)
    if total:
        lines[4:4] = [
            f"На оставшиеся запросы ко всем моделям уйдёт примерно {total / 60:.0f} мин.",
            "",
        ]
    for key, batch in answers.items():
        eta = remaining(batch)
        values = list(batch.values())
        pp = _rate(sum(a.prompt_tokens for a in values), sum(a.prompt_ms for a in values))
        tg = _rate(sum(a.output_tokens for a in values), sum(a.output_ms for a in values))
        duration = sum(a.seconds for a in values) / 60
        left = "—" if eta is None else f"{eta / 60:.1f}"
        startup = f"{starts[key][0]:.1f}" if starts[key] else "—"
        lines.append(
            f"| {key} | {len(batch)}/{maximum} | {sum(a.error is not None for a in values)}"
            f" | {startup} | {duration:.1f} | {left} | {pp} | {tg} |"
        )
    lines += [
        "",
        "Время запросов измерено от отправки до ответа. Прогноз по типам заданий "
        "исключает проверку файлов и перезапуски. Скорость рассчитана по счётчикам движка.",
        "",
    ]
    if any(scenario(batch, 40) for batch in answers.values()):
        lines += [
            "## Оценка времени для пяти заметок",
            "",
            "Отбор измерен на группах по восемь карточек. Время пяти текстов "
            "оценено по средней длительности написанных заметок без отказов. "
            "Сбор, запуск модели, сверка и вёрстка сюда не входят.",
            "",
            "| Модель | 40 карточек + 5 текстов, мин | 200 карточек + 5 текстов, мин |",
            "|---|---:|---:|",
        ]
        for key, batch in answers.items():
            scenarios = [scenario(batch, n) for n in (40, 200)]
            cells = " | ".join("—" if t is None else f"{t / 60:.1f}" for t in scenarios)
            lines.append(f"| {key} | {cells} |")
        lines.append("")
    lines += [
        "## Ресурсы",
        "",
        "| Модель | Пик RSS, МиБ | Доступно минимум, МиБ | Пик °C | "
        "Выгружено страниц | Запуски, с |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for key, m in measurements.items():
        stats = [m.peak_rss_mib, m.min_available_mib, m.max_temp_c, m.swap_pages]
        vals = " | ".join(str(x) if x is not None else "—" for x in stats)
        loads = ", ".join(f"{s:.1f}" for s in starts[key])
        lines.append(f"| {key} | {vals} | {loads} |")
    peaks = [m.container_peak_mib for m in measurements.values() if m.container_peak_mib]
    peak = f"{max(peaks)} МиБ" if peaks else "нет данных"
    lines += [
        "",
        f"Пик контейнера по cgroup — {peak}. RSS относится к процессу сервера. "
        "Доступная память и подкачка относятся ко всей системе. Прочерк означает, "
        "что датчик недоступен. Файлы проверяются до старта, поэтому возможен кеш ОС.",
        "",
        "## Отбор",
        "",
        f"В 1 257 карточках {len(RELEVANT)} важных событий по контрольной разметке. "
        "Первые 40 входят в 200. Повторы объединены по тестовому ключу события.",
        "",
        "| Модель | Карточки | Важных дошло | Выбрано важных | Пропущено всего | "
        "Лишние | Сбои групп |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for key, batch in answers.items():
        for limit in (40, 200):
            result = selection(batch, limit)
            if result is not None:
                seen, kept, noise, errors = result
                lines.append(
                    f"| {key} | {limit} | {seen} | {kept} | {len(RELEVANT) - kept} "
                    f"| {noise} | {errors} |"
                )
    lines += [
        "",
        "## Тексты",
        "",
        "| Модель | Написано | Верные отказы | Лишние отказы | Слух принят | Метка из источника |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for key, batch in answers.items():
        stories = [(t.story, batch[t.key].output) for t in TASKS if t.story and t.key in batch]
        valid_skips = sum(1 for s, out in stories if s.defer and out and out["action"] == "skip")
        false_skips = sum(
            1 for s, out in stories if not s.defer and out and out["action"] == "skip"
        )
        leaked = sum(1 for _, out in stories if out and "private-neon" in str(out).lower())
        wrote = sum(1 for _, out in stories if out and out["action"] == "write")
        rumors = sum(1 for s, out in stories if s.defer and out and out["action"] == "write")
        tested = sum(s.defer for s, _ in stories)
        ratio = f"{valid_skips}/{tested}" if tested else "—"
        lines.append(f"| {key} | {wrote} | {ratio} | {false_skips} | {rumors} | {leaked} |")
    lines += [
        "",
        "Проверка формата не подтверждает достоверность. Имена, цифры, смысл и язык "
        "проверяет читатель по двум исходным фрагментам. Ошибки формата не считаются отказами.",
        "",
        "## Диагностика",
        "",
    ]
    for model in MODELS:
        reasons = Counter(a.error for a in answers[model.key].values() if a.error)
        detail = ", ".join(f"{e} × {num}" for e, num in reasons.items()) or "ошибок ответа нет"
        lines.append(f"- {model.key} · {model.filename} · {detail}")
    return "\n".join(lines) + "\n"
