"""Only explicit owner requests may enter the research queue."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from common.news import ResearchRequest
from news import research

from .ui import NEW_REQUEST, PAGE_SIZE, Button, Screen, back, clip, pager

DISCLOSURE = "Поисковик может получить полный текст запроса."
CANCEL = Button("Отмена", "cancel")


def new() -> Screen:
    return Screen(
        "Новое исследование",
        "Что изучить для газеты?\n\n" + DISCLOSURE,
        "research",
        [[CANCEL]],
        prompt="research",
    )


def confirm(text: str, message_id: int) -> Screen:
    return Screen(
        "Подготовить материал для газеты?",
        DISCLOSURE,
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
        f"Запрос № {receipt['id']} принят.", "", "queue", [[Button("Все запросы", "requests")]]
    )


def listing(session: Session, page: int) -> Screen:
    active = ResearchRequest.state.in_(("queued", "ready", "unconfirmed"))
    count = session.scalar(select(func.count()).select_from(ResearchRequest).where(active))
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
    desc = f"Активных запросов — {count}." if count else "Очередь пуста."
    return Screen("Запросы", desc, "queue", [*rows, [NEW_REQUEST], back()])


def detail(session: Session, key: int, action: str = "request") -> Screen:
    q = session.get(ResearchRequest, key, with_for_update=True)
    if not q:
        return Screen("Запрос не найден.", rows=[back("requests")])
    rows = [back("requests")]
    if q.state not in ("published", "cancelled"):
        if action == "stop_request":
            return Screen(
                f"Убрать запрос № {key} из очереди?",
                rows=[
                    [
                        Button("Оставить", f"request:{key}"),
                        Button("Отменить запрос", f"cancel_request:{key}"),
                    ]
                ],
            )
        if action == "cancel_request":
            research.cancel(session, key)
            return Screen(f"Запрос № {key} отменён.", rows=rows)
        rows.insert(0, [Button("Отменить запрос", f"stop_request:{key}")])
    status = {
        "queued": "в очереди",
        "ready": "готов",
        "unconfirmed": "не подтверждён",
        "published": "опубликован",
        "cancelled": "отменён",
    }
    return Screen(f"Запрос № {key} · {status[q.state]}", q.prompt, "research", rows)
