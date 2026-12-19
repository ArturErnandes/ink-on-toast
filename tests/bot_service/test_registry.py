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
    assert "Активных лент — 1." in chat.say("/status")["text"]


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
    assert "Активных лент — 0." in chat.say("/status")["text"]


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
        s.add(PrintJob(issue_number=2, pdf_sha256="a" * 64, printer="Fake", state=State.UNKNOWN))
    chat.say("/start")
    status = chat.tap("Статус")["text"]
    assert "Активных лент — 39." in status
    assert "№ 002" in status and "неизвест" in status
