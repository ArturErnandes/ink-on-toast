import re

from bot.ui import COMMANDS, Button, Screen, home, render


def test_owner_menu_and_animated_icons() -> None:
    assert [cmd["command"] for cmd in COMMANDS] == ["start", "research"]
    page = home(empty=False)
    payload = render(page, "sample")
    assert '<tg-emoji emoji-id="5274194971627400747">🍞</tg-emoji>' in payload["text"]
    assert payload["link_preview_options"] == {"is_disabled": True}
    assert set(payload["reply_markup"]) == {"inline_keyboard"}
    keyboard = payload["reply_markup"]["inline_keyboard"]
    assert [[b["text"] for b in row] for row in keyboard] == [
        ["Новое исследование"],
        ["Материалы"],
        ["Темы", "Источники"],
        ["Запросы", "Статус"],
    ]
    assert keyboard[1][0]["icon_custom_emoji_id"] == "5276125211534601795"
    assert all(b["icon_custom_emoji_id"].isdigit() for row in keyboard for b in row)
    assert "Создать тему" in str(render(home(empty=True), "new"))
    assert "заметк" not in str(payload).lower()


def test_data_is_plain_text_and_actions_stay_server_side() -> None:
    button = Button("line\nbreak", "topic:" + "k" * 64, "topics")
    page = Screen("<a>&", "x</b>\n" + "💙" * 4096, "paper", [[button]])
    payload = render(page, "seed", custom=False)
    assert "&lt;a&gt;&amp;" in payload["text"] and "x&lt;/b&gt;" in payload["text"]
    assert len(re.sub("<[^>]+>", "", payload["text"]).encode("utf-16-le")) <= 8192
    assert "tg-emoji" not in payload["text"]
    data = payload["reply_markup"]["inline_keyboard"][0][0]
    assert "icon_custom_emoji_id" not in data
    assert "\n" not in data["text"]
    assert len(data["callback_data"].encode()) <= 64 and "kkk" not in data["callback_data"]
