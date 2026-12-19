from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from bot.ui import Data
from common.news import ResearchRequest, Topic
from common.telegram import Material
from news import research

from .chat import Chat, message

CHANNEL = {"type": "channel", "chat": {"username": "Example_Lab"}, "message_id": 357}
PRIVATE = {"type": "hidden_user", "sender_user_name": "Never store"}


def test_forwarded_commands_are_text_even_after_an_explicit_prompt(db: Engine) -> None:
    chat = Chat(db)
    chat.say("/research")
    view = chat.say("/research <b>secret</b>", forward_origin=CHANNEL)
    assert "Пост сохранён с приоритетом." in view["text"]
    chat.tap("Добавить комментарий")
    chat.say("Проверить точность <1%")
    chat.tap("Снять приоритет")
    assert "&lt;b&gt;secret&lt;/b&gt;" in chat.view["text"]
    old = chat.say("/research <b>secret</b>", forward_origin=CHANNEL)
    assert "уже в материалах" in old["text"] and "Проверить точность &lt;1%" in old["text"]
    assert "Изменить комментарий" in str(old)
    chat.tap("Убрать")
    assert "уже убран" in chat.say("https://t.me/example_lab/357")["text"]
    chat.tap("Вернуть")
    with Session(db) as s:
        item = s.scalars(select(Material)).one()
        assert item.url == "https://t.me/example_lab/357"
        assert not item.removed and not item.priority
        assert item.comment == "Проверить точность <1%"
        assert s.scalar(select(ResearchRequest)) is None
        assert s.scalar(select(Topic)) is None


def test_media_album_and_separate_private_post_do_not_download_files(db: Engine) -> None:
    chat = Chat(db)
    album: Data = dict(media_group_id="abc", photo=[{"file_id": "not-needed"}])
    chat.say(forward_origin=CHANNEL, **album)
    late = {**CHANNEL, "message_id": 358}
    assert not chat.receive(message(2, forward_origin=late, caption="Первый", **album))
    assert not chat.receive(message(3, forward_origin=late, caption="Первый", **album))
    duplicate = chat.say(forward_origin=late, caption="Первый", media_group_id="again")
    assert "уже в материалах" in duplicate["text"]
    chat.say(forward_origin=PRIVATE, video={"file_id": "ignored"}, caption="поищи про это")
    assert not research.requests(db, 1)
    with Session(db) as s:
        a, b = list(s.scalars(select(Material).order_by(Material.id)))
        assert a.body == "Первый" and a.url == "https://t.me/example_lab/357"
        assert b.body == "поищи про это" and b.url is None


def test_empty_media_requests_description_once_and_cannot_run_commands(db: Engine) -> None:
    chat = Chat(db)
    media: Data = {"forward_origin": PRIVATE, "media_group_id": "group", "photo": []}
    assert "описание" in chat.say(**media)["text"]
    assert not chat.receive(message(2, **media))
    with Session(db) as s:
        assert s.scalar(select(Material)) is None
    chat.say("Поищи про это")
    chat.say(caption="/research hidden", video={"file_id": "unused"})
    with Session(db) as s:
        assert list(s.scalars(select(Material.body).order_by(Material.id))) == [
            "Поищи про это",
            "/research hidden",
        ]
        assert s.scalar(select(ResearchRequest)) is None


def test_a_link_does_not_become_an_outbound_search(db: Engine) -> None:
    chat = Chat(db)
    url = "https://example.org/post?id=123&mode=reader"
    chat.say(url)
    chat.say(url)
    with Session(db) as s:
        item = s.scalars(select(Material)).one()
        assert item.url == url and item.kind == "link" and item.priority
    assert not research.requests(db, 1)


def test_card_separates_the_original_and_comment_and_quotes_untrusted_text(db: Engine) -> None:
    chat = Chat(db)
    chat.say("Задача <i>А</i> & Б")
    chat.tap("В редакцию")
    chat.tap("Добавить комментарий")
    view = chat.say("Что значит </blockquote>?")["text"]
    assert "<blockquote>Задача &lt;i&gt;А&lt;/i&gt; &amp; Б</blockquote>" in view
    assert "<b>Комментарий</b>" in view
    assert "<blockquote>Что значит &lt;/blockquote&gt;?</blockquote>" in view
    before = chat.tap("Изменить комментарий")
    assert "Что значит &lt;/blockquote&gt;?" in before["text"]
    assert "Что значит &lt;/blockquote&gt;?" in chat.tap("Отмена")["text"]
