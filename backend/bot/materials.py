"""Priority candidates for editorial review. Never fetch a URL or a Telegram file."""

import re
from hashlib import sha256
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from common.telegram import Material, MaterialKey

from .ui import MAIN, PAGE_SIZE, Button, Data, Line, Lines, Screen, back, clip, pager

NAMES = {"post": "Пост", "link": "Ссылка", "idea": "Идея"}
PUBLIC_NAME = r"[a-zA-Z][a-zA-Z0-9_]{0,31}"


def digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def public_original(message: Data) -> str | None:
    origin = message.get("forward_origin", {})
    if origin.get("type") != "channel":
        return None
    name = origin.get("chat", {}).get("username")
    number = origin.get("message_id")
    if (
        isinstance(name, str)
        and re.fullmatch(PUBLIC_NAME, name)
        and type(number) is int
        and number > 0
    ):
        return f"https://t.me/{name.lower()}/{number}"
    return None


def link(text: str) -> str | None:
    """Recognise a bare link, without inspecting the destination."""
    if not re.fullmatch(r"https://[^\s\\]+", text, re.I):
        return None
    try:
        parts = urlsplit(text)
        if not parts.hostname or parts.username is not None:
            return None
    except ValueError:
        return None
    post = re.fullmatch(rf"https://t\.me/({PUBLIC_NAME})/(\d+)/?", text, re.I)
    if post:
        return f"https://t.me/{post[1].lower()}/{post[2]}"
    return text


def save(
    session: Session,
    kind: str,
    body: str,
    delivery: str,
    *,
    url: str | None = None,
    album: str | None = None,
) -> Screen | None:
    """Index every public part of an album, including later updates in another poll."""
    primary = digest("url:" + url if url else delivery)
    keys = [primary] if album is None else [album, primary]
    known = dict(
        session.execute(
            select(MaterialKey.identity, MaterialKey.material_id).where(
                MaterialKey.identity.in_(keys)
            )
        )
        .tuples()
        .all()
    )
    previous = next((known[k] for k in keys if k in known), None)
    if previous is None:
        item = Material(kind=kind, body=body, url=url)
        session.add(item)
        session.flush()
    else:
        item = session.get_one(Material, previous, with_for_update=True)
        if not item.removed:
            if not item.url:
                item.url = url
            if body and not item.body:
                item.body = body
            elif (
                album in known
                and primary not in known
                and body
                and body not in item.body.split("\n")
            ):
                item.body = (item.body + "\n" + body)[:12000]
    for key in keys:
        if key not in known:
            session.add(MaterialKey(identity=key, material_id=item.id))
    if album in known:
        return None
    return card(item, "first" if previous is None else "repeat")


def listing(session: Session, page: int) -> Screen:
    query = (
        select(Material)
        .where(~Material.removed)
        .order_by(Material.id.desc())
        .offset(page * PAGE_SIZE)
        .limit(PAGE_SIZE + 1)
    )
    count = session.scalar(select(func.count()).select_from(Material).where(~Material.removed))
    buttons = [
        Button(
            clip(m.body or m.url or NAMES[m.kind], 32), f"card:{m.id}", "star" if m.priority else ""
        )
        for m in session.scalars(query)
    ]
    title = f"Материалы · {count}" if count else "Материалы"
    desc = (
        "У материалов со звездой выше приоритет при отборе."
        if count
        else "Пока пусто. Сюда попадут пересланные посты, ссылки и идеи для газеты."
    )
    return Screen(title, desc, "paper", [*pager(buttons, "materials", page), [MAIN]])


def card(item: Material, view: str = "detail") -> Screen:
    key = item.id
    if item.removed:
        title = "Материал убран." if view == "remove" else "Материал уже убран."
        return Screen(
            title,
            "Его можно вернуть в список для отбора.",
            "paper",
            [[Button("Вернуть", f"restore:{key}"), Button("К списку", "materials", "paper")]],
        )
    icon = "star" if item.priority else "paper"
    name = NAMES[item.kind]
    text: Lines = []
    if view == "first":
        verb = "сохранён" if item.kind == "post" else "сохранена"
        title = f"{name} {verb} с приоритетом."
        text.append("Добавить комментарий?")
    else:
        title = f"{name} № {key}"
        if view == "repeat":
            title = f"{name} уже в материалах."
        if view == "commented":
            title, icon = "Комментарий сохранён.", "comment"
        text.append("Приоритет выше обычного" if item.priority else "Обычный приоритет")
        if item.body:
            text.extend(["", Line(clip(item.body, 900), style="quote")])
        if item.url:
            text.append(clip(item.url, 1000))
        if item.comment:
            text.extend(
                [
                    "",
                    Line(bold="Комментарий", icon="comment"),
                    Line(clip(item.comment, 1600), style="quote"),
                ]
            )
    priority = (
        Button("Снять приоритет", f"normal:{key}")
        if item.priority
        else Button("В приоритет", f"priority:{key}")
    )
    label = "Изменить комментарий" if item.comment else "Добавить комментарий"
    rows = [
        [Button(label, f"comment:{key}", "comment")],
        [priority, Button("Убрать", f"remove:{key}")],
    ]
    rows.append([MAIN] if view == "first" else back("materials"))
    return Screen(title, text, icon, rows)


def action(session: Session, mode: str, key: int, text: str = "") -> Screen:
    item = session.get(Material, key, with_for_update=True)
    if not item:
        return Screen("Материал не найден.", rows=[back("materials")])
    if mode == "restore":
        item.removed = False
    if item.removed:
        return card(item)
    if mode == "comment":
        if not text:
            description: Lines = ["На что обратить внимание при отборе?"]
            if item.comment:
                description = [
                    Line(clip(item.comment, 1600), style="quote"),
                    "",
                    "Новое сообщение заменит этот комментарий.",
                ]
            return Screen(
                "Изменить комментарий" if item.comment else "Комментарий",
                description,
                "comment",
                [[Button("Отмена", f"card:{key}")]],
                prompt=f"comment:{key}",
            )
        item.comment = text
        return card(item, "commented")
    if mode == "remove":
        item.removed = True
    if mode in ("priority", "normal"):
        item.priority = mode == "priority"
    return card(item, mode)
