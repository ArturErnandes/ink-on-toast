"""Render a self-contained Russian review sheet. Generated strings are always plain text."""

import hashlib
from html import escape
from pathlib import Path

from . import writing
from .cases import STORIES
from .engine import Answer
from .models import catalogue
from .report import TASKS, Answers


def _variant(answer: Answer, label: str, key: str, model: str) -> str:
    output = answer.output
    if not output:
        article = "<p>Ответ не прошёл проверку формата.</p>"
    elif output["action"] == "skip":
        article = "<p>Пропустить материал.</p>"
    else:
        refs = ", ".join(str(i) for i in output["sources"])
        article = (
            f"<h3>{escape(output['title'])}</h3><p>{escape(output['body'])}</p>"
            f"<small>Источники · {refs}</small>"
        )
    return f"""<article>
        <header><b>{label}</b> <span class="identity" hidden>{escape(model)}</span></header>
        <div>{article}</div>
        <label>Оценка варианта {label}
        <select data-model="{escape(model)}" id="{key}-{label}">
        <option value="">Без оценки</option>
        <option value="ready">Готово / верный отказ</option>
        <option value="edit">Нужна правка</option>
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
    sections: list[str] = []
    for task in writing.TASKS if writers else TASKS:
        s = task.story
        if not s:
            continue
        articles = []
        hints = []
        for k, label in zip(order[task.key], "АБВ", strict=True):
            answer = answers[k][task.key]
            articles.append(_variant(answer, label, task.key, names[k]))
            if writers and answer.output and (flags := writing.flags(task.key, answer.output)):
                notes = ", ".join(writing.LABELS[flag] for flag in flags)
                hints.append(f"<li>Вариант {label} · {escape(notes)}</li>")
        tips = f"<ul>{''.join(hints)}</ul>" if hints else ""
        hidden = " data-new hidden" if len(sections) >= len(STORIES) else ""
        sections.append(f"""<section{hidden}>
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
        .replace("@@CASES@@", content)
    )
