"""Manage the existing PostgreSQL registry without ever fetching a submitted address."""

from secrets import token_hex

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from common.news import Source, SourceTopic, Topic
from common.telegram import Dialog
from news import NewsError, registry
from news.web import endpoint

from .ui import NEW_TOPIC, PAGE_SIZE, Button, Screen, back, clip, pager


def _topic_input(key: str = "", draft: str | None = None, error: str = "") -> Screen:
    cancel = "choose_topic" if draft else f"topic:{key}" if key else "topics"
    return Screen(
        "Название темы" if key else "Новая тема",
        error or ("Как теперь назвать тему?" if key else "Как назвать тему?"),
        "topics",
        [[Button("Отмена", cancel)]],
        prompt=f"name_topic:{key}",
        draft=draft,
    )


def _topics(session: Session, page: int, draft: str | None) -> Screen:
    query = (
        select(Topic).order_by(Topic.name, Topic.key).offset(page * PAGE_SIZE).limit(PAGE_SIZE + 1)
    )
    labels = [
        Button(
            clip(t.name, 32) + ("" if t.enabled else " · выкл."),
            ("add_here:" if draft else "topic:") + t.key,
        )
        for t in session.scalars(query)
    ]
    if draft:
        rows = pager(labels, "choose_topic", page)
        return Screen(
            "К какой теме отнести источник?",
            "",
            "topics",
            [*rows, [NEW_TOPIC], [Button("Отмена", "sources")]],
            draft=draft,
        )
    rows = pager(labels, "topics", page)
    return Screen(
        "Темы", "В сборе участвуют только включённые темы.", "topics", [*rows, [NEW_TOPIC], back()]
    )


def _topic(session: Session, key: str, *, created: bool = False) -> Screen:
    topic = session.get_one(Topic, key)
    count = session.scalar(
        select(func.count()).select_from(SourceTopic).where(SourceTopic.topic_key == key)
    )
    status = "Тема включена." if topic.enabled else "Тема отключена."
    desc = "Тема добавлена." if created else status
    desc += f" Источников — {count}." if count else " Источников пока нет."
    toggle = (
        Button("Отключить", f"topic_off:{key}")
        if topic.enabled
        else Button("Включить", f"topic_on:{key}")
    )
    return Screen(
        topic.name,
        desc,
        "topics",
        [
            [Button("Добавить источник", f"new_source:{key}", "sources")],
            [toggle, Button("Переименовать", f"rename_topic:{key}")],
            back("topics"),
        ],
    )


def _sources(session: Session, page: int) -> Screen:
    query = (
        select(Source)
        .order_by(Source.priority.desc(), Source.name, Source.key)
        .offset(page * PAGE_SIZE)
        .limit(PAGE_SIZE + 1)
    )
    buttons = []
    for src in session.scalars(query):
        name = clip(src.name, 30)
        if src.kind == "telegram":
            name += " · TG"
        if not src.enabled:
            name += " · выкл."
        buttons.append(Button(name, f"source:{src.key}", "star" if src.priority else ""))
    rows = pager(buttons, "sources", page)
    desc = (
        "Новости поступают из RSS и Atom. Чтение каналов Telegram пока отключено."
        if buttons
        else "Можно добавить ленту RSS, Atom или публичный канал."
    )
    return Screen(
        "Источники",
        desc,
        "sources",
        [*rows, [Button("Добавить источник", "new_source", "sources")], back()],
    )


def _source(session: Session, key: str, *, created: bool = False) -> Screen:
    src = session.get_one(Source, key)
    topics = list(
        session.scalars(
            select(Topic)
            .join(SourceTopic)
            .where(SourceTopic.source_key == key)
            .order_by(Topic.name)
        )
    )
    desc = "Источник добавлен.\n" if created else ""
    desc += src.url + "\nТемы · " + clip(", ".join(t.name for t in topics), 850)
    desc += "\nПриоритет · " + ("повышенный" if src.priority else "обычный")
    if not src.enabled:
        desc += "\nИсточник отключён."
    elif src.kind == "telegram":
        desc += "\nКанал в списке. Чтение пока отключено."
    elif not any(t.enabled for t in topics):
        desc += "\nВсе темы отключены."
    else:
        desc += "\nИсточник включён."
    toggle = (
        Button("Отключить", f"source_off:{key}")
        if src.enabled
        else Button("Включить", f"source_on:{key}")
    )
    priority = (
        Button("Снять приоритет", f"source_normal:{key}", "star")
        if src.priority
        else Button("Повысить приоритет", f"source_priority:{key}", "star")
    )
    return Screen(
        src.name,
        desc,
        "sources",
        [
            [toggle, Button("Изменить темы", f"tags:{key}")],
            [priority],
            back("sources"),
        ],
    )


def _tags(session: Session, mode: str, arg: str) -> Screen:
    key, _, suffix = arg.partition(":")
    src = session.get_one(Source, key, with_for_update=True)
    selected = set(
        session.scalars(select(SourceTopic.topic_key).where(SourceTopic.source_key == key))
    )
    desc = "Выбранные темы отмечены галочкой. Изменения сохраняются сразу."
    if mode != "tags":
        topic, _, suffix = suffix.partition(":")
        if mode == "tag_off" and selected == {topic}:
            desc = "Нужна хотя бы одна тема. Сначала можно добавить другую."
        else:
            if mode == "tag_on":
                selected.add(topic)
            else:
                selected.discard(topic)
            registry.edit_source(session, key, topics=sorted(selected))
    page = int(suffix or 0)
    query = (
        select(Topic).order_by(Topic.name, Topic.key).offset(page * PAGE_SIZE).limit(PAGE_SIZE + 1)
    )
    buttons = []
    for t in session.scalars(query):
        prefix, action = ("✓ ", "tag_off") if t.key in selected else ("", "tag_on")
        buttons.append(Button(prefix + clip(t.name, 32), f"{action}:{key}:{t.key}:{page}"))
    rows = pager(buttons, f"tags:{key}", page)
    return Screen(src.name, desc, "topics", [*rows, [Button("Готово", f"source:{key}")]])


def _source_input(key: str = "", error: str = "") -> Screen:
    return Screen(
        "Новый источник",
        error or "HTTPS-ссылка на RSS или Atom либо @имя публичного канала.",
        "sources",
        [[Button("Отмена", f"topic:{key}" if key else "sources")]],
        prompt=f"address:{key}",
    )


def _add_source(session: Session, text: str, key: str) -> Screen:
    try:
        if text.startswith("@"):
            spec = registry.channel(text, key or "pending")
        else:
            host, _ = endpoint(text)
            if "#" in text or len(text.encode()) > 2048:
                raise NewsError("Invalid feed URL")
            spec = registry.SourceSpec("feed-" + token_hex(6), host, text, (key,))
    except NewsError:
        return _source_input(key, "Нужна публичная HTTPS-ссылка на ленту или @имя канала.")
    existing = session.scalar(select(Source.key).where(Source.url == spec.url))
    if existing:
        return Screen(
            "Источник уже в списке.",
            rows=[
                [Button("Показать", f"source:{existing}")],
                back("sources"),
            ],
        )
    if not key:
        return _topics(session, 0, text)
    registry.add_source(session, spec)
    return _source(session, spec.key, created=True)


def input_text(session: Session, mode: str, key: str, text: str, draft: str | None) -> Screen:
    if mode == "address":
        return _add_source(session, text, key)
    if len(text) > 50 or not text.isprintable():
        return _topic_input(key, draft, "Нужно название в одну строку до 50 символов.")
    names = session.scalars(select(Topic.name).where(Topic.key != key))
    if any(name.casefold() == text.casefold() for name in names):
        return _topic_input(key, draft, "Такая тема уже есть. Подойдёт другое название.")
    if key:
        registry.edit_topic(session, key, name=text)
        return _topic(session, key)
    key = "topic-" + token_hex(6)
    registry.add_topic(session, key, text)
    return _add_source(session, draft, key) if draft else _topic(session, key, created=True)


def action(session: Session, mode: str, arg: str, dialog: Dialog) -> Screen | None:
    if mode in ("topics", "choose_topic"):
        return _topics(session, int(arg or 0), dialog.draft)
    if mode in ("new_topic", "rename_topic"):
        return _topic_input(arg, dialog.draft)
    if mode in ("topic", "topic_on", "topic_off"):
        if mode != "topic":
            registry.edit_topic(session, arg, enabled=mode == "topic_on")
        return _topic(session, arg)
    if mode == "sources":
        return _sources(session, int(arg or 0))
    if mode == "new_source":
        return _source_input(arg)
    if mode == "add_here" and dialog.draft:
        return _add_source(session, dialog.draft, arg)
    if mode in ("tags", "tag_on", "tag_off"):
        return _tags(session, mode, arg)
    if mode in ("source", "source_on", "source_off", "source_normal", "source_priority"):
        if mode in ("source_on", "source_off"):
            registry.edit_source(session, arg, enabled=mode == "source_on")
        if mode in ("source_normal", "source_priority"):
            registry.edit_source(session, arg, priority=10 if mode == "source_priority" else 0)
        return _source(session, arg)
    return None
