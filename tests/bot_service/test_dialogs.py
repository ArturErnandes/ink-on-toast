from datetime import timedelta

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from common.news import ResearchRequest
from common.telegram import Dialog, Material
from news import research

from .chat import OWNER, Chat, callback, choice, message


def drafts(db: Engine) -> list[str]:
    with Session(db) as s:
        return list(s.scalars(select(Dialog.draft).where(Dialog.draft.is_not(None))))


def test_only_owner_in_private_chat_can_write_or_press_buttons(db: Engine) -> None:
    chat = Chat(db)
    for extra in (
        {"from": {"id": 41}},
        {"chat": {"type": "group", "id": OWNER}},
        {"chat": {"type": "private", "id": 123}},
        {"business_connection_id": "not-owner"},
        {"via_bot": {"id": 45}},
    ):
        assert chat.receive(message(chat.n + 1, "/research secret", **extra)) is None
    assert not research.requests(db, 5)
    button = choice(chat.say("Датчики"), "В редакцию")
    assert chat.receive(callback(20, button, **{"from": {"id": 41}})) is None
    assert chat.receive(callback(21, button, message={"chat": {"id": 42}})) is None
    for i, bad in enumerate(("", "idea", button + "77", "x:-1", "X" * 100), 22):
        result = chat.receive(callback(i, bad))
        assert result and result.notice and result.screen is None
    assert drafts(db) == ["Датчики"]
    assert "приоритетом" in chat.tap("В редакцию")["text"]
    assert drafts(db) == []


def test_drafts_are_independent_one_use_and_do_not_renew_their_expiry(db: Engine) -> None:
    chat = Chat(db)
    first = chat.say("Идея № 1")
    chat.now += timedelta(hours=1)
    second = chat.say("Идея № 2")
    assert sorted(drafts(db)) == ["Идея № 1", "Идея № 2"]
    assert not research.requests(db, 3)
    with Session(db) as s:
        assert s.scalar(select(Material)) is None
    chat.now += timedelta(hours=22, minutes=59)
    confirm = chat.tap("Исследовать", first)
    assert "Поисковик" in confirm["text"]
    assert not research.requests(db, 3)
    chat.now += timedelta(minutes=1)
    result = chat.receive(callback(4, choice(confirm, "В очередь")))
    assert result and result.notice and result.screen is None
    assert drafts(db) == ["Идея № 2"]
    chat.tap("В редакцию", second)
    assert drafts(db) == []
    stale = chat.receive(callback(6, choice(second, "Исследовать")))
    assert stale and stale.notice
    assert not research.requests(db, 3)
    with Session(db) as s:
        entry = s.scalars(select(Material)).one()
        assert entry.body == "Идея № 2" and entry.priority and entry.kind == "idea"


def test_cancel_and_idle_cleanup_do_not_leave_text(db: Engine) -> None:
    chat = Chat(db)
    chat.say("Не сохранять")
    chat.tap("Отмена")
    chat.say("поищи, как устроен датчик")
    chat.tap("Отмена")
    assert not drafts(db)
    chat.say("Истечёт")
    chat.now += timedelta(days=1)
    assert chat.bot().offset(chat.now) == chat.n + 1
    assert not drafts(db)
    assert not research.requests(db, 3)
    chat.now += timedelta(days=7)
    assert chat.bot().offset(chat.now) == 0


def test_research_paths_receipt_and_cancel(db: Engine) -> None:
    chat = Chat(db)
    assert "Создать тему" in str(chat.say("/start"))
    assert "Поисковик" in chat.tap("Новое исследование")["text"]
    assert "Запрос № 1 принят" in chat.say("Оптика")["text"]
    assert not chat.receive(message(3, "Оптика"))
    assert "Запрос № 2 принят" in chat.say("/research@toast_test_bot Призмы")["text"]
    assert not chat.receive(message(4, "/research@toast_test_bot Призмы"))
    assert "Поисковик" in chat.say("Поищи про лазер")["text"]
    assert "Запрос № 3 принят" in chat.tap("В очередь")["text"]
    chat.say("Линза")
    chat.tap("Исследовать")
    chat.tap("В очередь")
    chat.tap("Все запросы")
    chat.tap("№ 1 · Оптика")
    chat.tap("Отменить запрос")
    assert research.details(db, 1)["state"] == "queued"
    chat.tap("Оставить")
    chat.tap("Отменить запрос")
    chat.tap("Отменить запрос")
    assert research.details(db, 1)["state"] == "cancelled"
    with Session(db) as s:
        assert list(s.scalars(select(ResearchRequest.prompt).order_by(ResearchRequest.id))) == [
            "Оптика",
            "Призмы",
            "Поищи про лазер",
            "Линза",
        ]
    assert not drafts(db)


def test_typed_cancel_discards_latest_open_choice(db: Engine) -> None:
    chat = Chat(db)
    chat.say("Оставить")
    latest = chat.say("Стереть")
    chat.say("/cancel")
    assert drafts(db) == ["Оставить"]
    stale = chat.receive(callback(4, choice(latest, "В редакцию")))
    assert stale and stale.notice
    assert drafts(db) == ["Оставить"]


def test_deleted_registry_entry_and_invalid_content_do_not_stall_polling(db: Engine) -> None:
    from sqlalchemy import delete

    from common.news import Topic
    from news import registry

    registry.add_topic(db, "gone", "Исчезнет")
    chat = Chat(db)
    chat.say("/start")
    chat.tap("Темы")
    with db.begin() as conn:
        conn.execute(delete(Topic))
    stale = chat.receive(callback(3, choice(chat.view, "Исчезнет")))
    assert stale and stale.notice
    assert "текст" in chat.say("/research a\x00b")["text"].lower()
    assert not research.requests(db, 1)
    assert "принят" in chat.say("/research Датчик")["text"]


def test_competing_clicks_can_commit_only_one_choice(db: Engine) -> None:
    from concurrent.futures import ThreadPoolExecutor

    chat = Chat(db)
    pending = chat.say("Одно предложение")
    update = callback(2, choice(pending, "В редакцию"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: chat.bot().consume(update, chat.now), range(2)))
    assert sum(reply is not None for reply in replies) == 1
    with Session(db) as s:
        assert s.scalars(select(Material.body)).one() == "Одно предложение"
    assert drafts(db) == []


def test_week_of_silence_can_reset_the_polling_sequence(db: Engine) -> None:
    chat = Chat(db)
    assert chat.receive(message(500000, "/start"))
    chat.now += timedelta(days=8)
    assert chat.bot().offset(chat.now) == 0
    assert chat.receive(message(8, "/research Новая тема"))
    assert not chat.receive(message(8, "/research Новая тема"))
    assert chat.bot().offset(chat.now) == 9
    assert len(research.requests(db, 5)) == 1
