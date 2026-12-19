from datetime import UTC, date, datetime, timedelta

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from common.archived_edition import Edition, PublicationState
from common.print_job import PrintJob, State
from news import registry

from .chat import Chat, keyboard


def test_create_and_rename_topic_then_add_a_feed_and_channel(db: Engine) -> None:
    chat = Chat(db)
    chat.say("/start")
    chat.tap("Создать тему")
    assert "Тема добавлена" in chat.say("Техника")["text"]
    chat.tap("Переименовать")
    chat.say("Роботы")
    chat.tap("Отключить")
    assert registry.topics(db)[0]["enabled"] is False
    chat.tap("Включить")
    chat.tap("Добавить источник")
    assert "Источник добавлен" in chat.say("https://robot.example/feed")["text"]
    chat.tap("Повысить приоритет")
    assert registry.sources(db)[0]["priority"] == 10
    chat.tap("Отключить")
    assert registry.sources(db)[0]["enabled"] is False
    chat.tap("Включить")
    chat.tap("Назад")
    chat.tap("Добавить источник")
    chat.say("@RobotNews")
    assert "Чтение" in chat.tap("Роботы")["text"]
    assert len(registry.sources(db)) == 2
    assert {s["kind"] for s in registry.sources(db)} == {"feed", "telegram"}
    assert registry.topics(db)[0]["name"] == "Роботы"
    assert "<b>1</b> активная лента" in chat.say("/status")["text"]


def test_multi_topic_sources_keep_unrelated_tags_and_never_lose_the_last(db: Engine) -> None:
    registry.initialize(db, topics={"a": "Один", "b": "Два", "c": "Три"})
    registry.add_feed(db, "x" * 64, "Датчики", "https://robot.example/rss", ["a", "b"])
    chat = Chat(db)
    chat.say("/start")
    chat.tap("Источники")
    chat.tap("Датчики")
    chat.tap("Изменить темы")
    chat.tap("Три")
    chat.tap("✓ Один")
    assert registry.sources(db)[0]["topics"] == ["b", "c"]
    chat.tap("✓ Два")
    assert "одна тема" in chat.tap("✓ Три")["text"]
    assert registry.sources(db)[0]["topics"] == ["c"]
    chat.tap("Готово")
    assert "Три" in chat.view["text"]
    registry.edit_topic(db, "c", enabled=False)
    assert "<b>0</b> активных лент" in chat.say("/status")["text"]


def test_validate_duplicates_and_create_a_topic_while_adding_a_source(db: Engine) -> None:
    registry.add_topic(db, "a", "Данные")
    chat = Chat(db)
    chat.say("/start")
    chat.tap("Темы")
    chat.tap("Создать тему")
    assert "уже есть" in chat.say("дАнНыЕ")["text"]
    assert len(registry.topics(db)) == 1
    chat.say("/start")
    chat.tap("Источники")
    chat.tap("Добавить источник")
    for bad in [
        "http://demo.example",
        "https://t.me/example",
        "https://127.0.0.1/a",
        "https://u:p@demo.example",
        "@ab",
    ]:
        assert "HTTPS" in chat.say(bad)["text"]
    assert not registry.sources(db)
    chat.say("@Demo_Channel")
    chat.tap("Создать тему")
    chat.say("Проекты")
    assert len(registry.topics(db)) == 2
    assert len(registry.sources(db)) == 1
    chat.tap("Назад")
    chat.tap("Добавить источник")
    assert "уже в списке" in chat.say("@DEMO_channel")["text"]
    chat.tap("Показать")
    assert "Проекты" in chat.view["text"] and len(registry.sources(db)) == 1


def test_page_through_39_sources_and_read_status_from_the_ledger(db: Engine) -> None:
    registry.initialize(
        db,
        [
            registry.SourceSpec(
                f"feed{i}", f"Feed {i:02d}", f"https://s{i}.example/feed", ("a", "b")
            )
            for i in range(39)
        ],
        topics={"a": "Тема А", "b": "Тема Б"},
    )
    chat = Chat(db)
    chat.say("/start")
    chat.tap("Источники")
    names: list[str] = []
    while True:
        labels = [b["text"] for b in keyboard(chat.view)]
        names.extend(t for t in labels if t.startswith("Feed"))
        if "Далее ›" not in labels:
            break
        chat.tap("Далее ›")
    assert len(names) == len(set(names)) == 39
    chat.tap("‹ Назад")
    assert "Далее ›" in str(chat.view)
    now = datetime.now(UTC)
    with Session(db) as s, s.begin():
        s.add(
            Edition(
                number=2,
                date=date.today(),
                format="daily",
                period_start=now - timedelta(days=1),
                period_end=now,
                start_offset_minutes=0,
                end_offset_minutes=0,
                source_sha256="b" * 64,
                state=PublicationState.READY,
                pdf_sha256="a" * 64,
                pages=1,
            )
        )
        s.add(PrintJob(issue_number=1, pdf_sha256="a" * 64, printer="Fake", state=State.UNKNOWN))
    chat.say("/start")
    status = chat.tap("Статус")["text"]
    assert "<b>39</b> активных лент" in status
    assert "В архиве</b> · № 002" in status
    assert "Печать</b> · № 001" in status and "неизвест" in status
    assert "Печать</b> · № 002" not in status


def test_status_counts_only_active_feeds_selected_materials_and_queued_requests(db: Engine) -> None:
    from news import research

    registry.initialize(
        db,
        [
            registry.SourceSpec(f"feed{i}", f"Feed {i}", f"https://s{i}.example/feed", ("a", "b"))
            for i in range(35)
        ],
        topics={"a": "Оптика", "b": "Техника"},
    )
    registry.edit_source(db, "feed0", enabled=False)
    registry.add_source(db, registry.channel("@ExampleFeed", "a"))
    chat = Chat(db)
    empty = chat.say("/status")
    assert "<b>34</b> активные ленты" in empty["text"]
    assert "журнал" not in empty["text"].lower()
    assert "№" not in empty["text"]
    chat.tap("Новое исследование")
    chat.say("Лазер")
    research.submit(db, "demo", "Только после подтверждения", confirm_first=True)
    chat.say("https://science.example/skip")
    chat.tap("Убрать")
    chat.say("https://science.example/keep")
    chat.say("Зеркала")
    chat.tap("В редакцию")
    data = chat.say("/status")
    assert "<b>2</b> материала для отбора" in data["text"]
    assert "<b>1</b> запрос в очереди" in data["text"]
    assert "<b>34</b> активные ленты" in data["text"]
    assert {b["text"] for b in keyboard(data)} >= {"Материалы", "Запросы"}
    assert "Только после" not in data["text"]


def test_cancel_nested_topic_creation_returns_to_source_without_saving(db: Engine) -> None:
    registry.add_topic(db, "space", "Космос")
    chat = Chat(db)
    chat.say("/start")
    chat.tap("Источники")
    chat.tap("Добавить источник")
    choose = chat.say("https://cosmos.example/feed")
    chat.tap("Создать тему")
    assert chat.say("/cancel")["text"] == choose["text"]
    assert len(registry.topics(db)) == 1
    assert not registry.sources(db)
    assert "Источник добавлен" in chat.tap("Космос")["text"]
    assert registry.sources(db)[0]["topics"] == ["space"]
