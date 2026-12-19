"""Render a self-contained Russian review sheet. Generated strings are always plain text."""

import hashlib
from html import escape
from pathlib import Path

from .engine import Answer
from .models import MODELS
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


def review(answers: Answers, order: dict[str, list[str]]) -> str:
    names = {
        m.key: m.filename.removesuffix(".gguf").removesuffix("-Q4_K_M").removesuffix("-q4_k_m")
        for m in MODELS
    }
    sections = []
    for task in TASKS:
        s = task.story
        if not s:
            continue
        articles = "".join(
            _variant(answers[k][task.key], label, task.key, names[k])
            for k, label in zip(order[task.key], "АБВ", strict=True)
        )
        sections.append(f"""<section>
          <h2>Сюжет {task.key[-2:]} <small>{s.languages.upper()}</small></h2>
          <ol><li>{escape(s.first)}</li><li>{escape(s.second)}</li></ol>
          <details><summary>Что проверить</summary><p>{escape(s.check)}</p></details>
          <div class="grid">{articles}</div>
        </section>""")
    content = "\n".join(sections)
    identity = hashlib.sha256(content.encode()).hexdigest()[:20]
    template = Path(__file__).with_name("review.html").read_text(encoding="utf-8")
    return template.replace("@@ID@@", identity).replace("@@CASES@@", content)
