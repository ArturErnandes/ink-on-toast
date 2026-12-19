"""Only explicit owner requests may enter the research queue."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from common.news import ResearchRequest
from news import research

from .ui import MAIN, NEW_REQUEST, PAGE_SIZE, Button, Line, Lines, Screen, back, clip, pager

DISCLOSURE = "Поисковик может получить полный текст запроса."
CANCEL = Button("Отмена", "cancel")


def new() -> Screen:
    return Screen(
        "Новое исследование",
        [
            "",
            "Какой вопрос разобрать в газете?",
            "",
            Line("Например, почему телефон быстрее разряжается на морозе?", style="quote"),
            "",
            Line(DISCLOSURE, style="note"),
        ],
        "research",
        [[CANCEL]],
        prompt="research",
    )


def confirm(text: str, message_id: int) -> Screen:
    return Screen(
        "Поставить запрос в очередь?",
        [Line(DISCLOSURE, style="note")],
        "research",
        [[Button("В очередь", "submit", "queue"), CANCEL]],
        draft=text,
        origin_id=message_id,
    )


def submit(session: Session, key: str, text: str) -> Screen:
    receipt = research.submit(session, key, text)
    if receipt["state"] != "queued":
        return detail(session, int(receipt["id"]))
    return Screen(
        f"Запрос № {receipt['id']} принят",
        "Тема в очереди на исследование.",
        "queue",
        [[Button("Все запросы", "requests", "queue")], [MAIN]],
    )


def listing(session: Session, page: int) -> Screen:
    labels = {"queued": "В очереди", "ready": "Готово", "unconfirmed": "Без подтверждения"}
    active = ResearchRequest.state.in_(labels.keys())
    counts = dict(
        session.execute(
            select(ResearchRequest.state, func.count())
            .where(active)
            .group_by(ResearchRequest.state)
        )
        .tuples()
        .all()
    )
    query = (
        select(ResearchRequest)
        .where(active)
        .order_by(ResearchRequest.id.desc())
        .offset(page * PAGE_SIZE)
        .limit(PAGE_SIZE + 1)
    )
    buttons = [
        Button(f"№ {q.id} · {clip(q.prompt, 29)}", f"request:{q.id}")
        for q in session.scalars(query)
    ]
    rows = pager(buttons, "requests", page)
    desc: Lines = [
        Line(f"· {counts[state]}", bold=label) for state, label in labels.items() if state in counts
    ]
    if not desc:
        desc.append("Пока нет запросов. Для исследования хватит темы или вопроса.")
    return Screen("Запросы", desc, "queue", [*rows, [NEW_REQUEST], [MAIN]])


def detail(session: Session, key: int, action: str = "request") -> Screen:
    q = session.get(ResearchRequest, key, with_for_update=True)
    if not q:
        return Screen(
            "Запрос не найден", "Можно открыть список запросов.", "queue", rows=[back("requests")]
        )
    rows = [back("requests")]
    if q.state not in ("published", "cancelled"):
        if action == "stop_request":
            return Screen(
                f"Отменить запрос № {key}?",
                [Line(clip(q.prompt, 380), style="quote")],
                "research",
                rows=[
                    [
                        Button("Оставить", f"request:{key}"),
                        Button("Отменить запрос", f"cancel_request:{key}"),
                    ]
                ],
            )
        if action == "cancel_request":
            research.cancel(session, key)
            return Screen(
                f"Запрос № {key} отменён",
                icon="queue",
                rows=[[Button("Все запросы", "requests", "queue")], [MAIN]],
            )
        rows.insert(0, [Button("Отменить запрос", f"stop_request:{key}")])
    status = {
        "queued": "в очереди",
        "ready": "готов",
        "unconfirmed": "не подтверждён",
        "published": "опубликован",
        "cancelled": "отменён",
    }
    return Screen(
        f"Запрос № {key} · {status[q.state]}", [Line(q.prompt, style="quote")], "research", rows
    )
