"""Render a self-contained Russian review sheet. Generated strings are always plain text."""

import hashlib
from html import escape
from pathlib import Path
from typing import Any

from . import editorial, writing
from .cases import STORIES, Task
from .models import catalogue
from .report import TASKS, Answers


def _variant(
    output: dict[str, Any] | None, label: str, key: str, model: str, *, claims: bool = False
) -> str:
    if not output:
        article = "<p>Ответ не прошёл проверку формата.</p>"
    elif output["action"] in ("skip", "hold"):
        article = "<p>Пропустить материал.</p>"
    else:
        refs = ", ".join(str(i) for i in output["sources"])
        article = (
            f"<h3>{escape(output['title'])}</h3><p>{escape(output['body'])}</p>"
            f"<small>Источники · {refs}</small>"
        )
    written = " data-written" if claims and output and output["action"] == "write" else ""
    edit = "Нужна лёгкая правка" if claims else "Нужна правка"
    return f"""<article{written}>
        <header><b>{label}</b> <span class="identity" hidden>{escape(model)}</span></header>
        <div>{article}</div>
        <label>Оценка варианта {label}
        <select data-model="{escape(model)}" id="{key}-{label}">
        <option value="">Без оценки</option>
        <option value="ready">Готово / верный отказ</option>
        <option value="edit">{edit}</option>
        <option value="redo">Переписать / ложный отказ</option>
        <option value="fail">Критическая ошибка</option>
        </select></label>
    </article>"""


def review(answers: Answers, order: dict[str, list[str]], *, suite: str = "classic") -> str:
    writers = suite == "writing"
    names = {
        m.key: (
            m.repo.split("/")[1].removesuffix("-GGUF")
            if writers
            else m.filename.removesuffix(".gguf").removesuffix("-Q4_K_M").removesuffix("-q4_k_m")
        )
        for m in catalogue(suite)
    }
    outputs = {key: {k: a.output for k, a in batch.items()} for key, batch in answers.items()}
    return sheet(writing.TASKS if writers else TASKS, outputs, order, names, suite)


def sheet(
    tasks: list[Task],
    outputs: dict[str, dict[str, dict[str, Any] | None]],
    order: dict[str, list[str]],
    names: dict[str, str],
    suite: str,
) -> str:
    claims = suite == "factcheck"
    paired = suite in ("editorial", "factcheck")
    first = len(editorial.TASKS) if claims else len(writing.TASKS) if paired else len(STORIES)
    sections: list[str] = []
    for task in tasks:
        s = task.story
        if not s:
            continue
        articles = []
        hints = []
        for k, label in zip(order[task.key], "АБВ"[: len(names)], strict=True):
            output = outputs[k][task.key]
            articles.append(_variant(output, label, task.key, names[k], claims=claims))
            if (
                suite != "classic"
                and output
                and output["action"] == "write"
                and (flags := writing.flags(task.key, output))
            ):
                notes = ", ".join(writing.LABELS[flag] for flag in flags)
                hints.append(f"<li>Вариант {label} · {escape(notes)}</li>")
        tips = f"<ul>{''.join(hints)}</ul>" if hints else ""
        hidden = " data-new hidden" if len(sections) >= first else ""
        target = " data-confirmed" if claims and not s.defer else ""
        sections.append(f"""<section{hidden}{target}>
          <h2>Сюжет {task.key[-2:]} <small>{s.languages.upper()}</small></h2>
          <ol><li>{escape(s.first)}</li><li>{escape(s.second)}</li></ol>
          <details><summary>Что проверить</summary><p>{escape(s.check)}</p>{tips}</details>
          <div class="grid">{"".join(articles)}</div>
        </section>""")
    content = "\n".join(sections)
    identity = hashlib.sha256(content.encode()).hexdigest()[:20]
    template = Path(__file__).with_name("review.html").read_text(encoding="utf-8")
    return (
        template.replace("@@ID@@", identity)
        .replace("@@COUNT@@", str(len(sections)))
        .replace("@@FIRST@@", str(first))
        .replace("@@NEW@@", str(len(sections) - first))
        .replace("@@COLUMNS@@", str(len(names)))
        .replace("@@SHOW@@", "методы" if paired else "модели")
        .replace("@@TITLE@@", "Какой текст лучше?" if paired else "Кому доверить заметку?")
        .replace("@@CASES@@", content)
    )
