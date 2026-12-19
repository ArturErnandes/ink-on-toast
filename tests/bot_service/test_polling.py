import logging
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError

from bot.api import ApiError
from bot.polling import Runner, connect
from bot.service import Bot
from bot.ui import COMMANDS, Data
from news import research

from .chat import BOT, OWNER, callback, choice, message


class Telegram:
    """No network. Preserve each outbound API body for assertions."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Data]] = []
        self.batch: list[Data] = []
        self.fail: dict[str, ApiError] = {}
        self.webhook = ""

    def call(self, method: str, **payload: Any) -> Any:
        self.calls.append((method, payload))
        if error := self.fail.pop(method, None):
            raise error
        if method == "getMe":
            return {"id": BOT, "is_bot": True, "username": "toast_test_bot"}
        if method == "getWebhookInfo":
            return {"url": self.webhook}
        if method == "getUpdates":
            batch, self.batch = self.batch, []
            return batch
        assert method in (
            "setMyCommands",
            "setChatMenuButton",
            "sendMessage",
            "editMessageText",
            "answerCallbackQuery",
        )
        return True

    def sent(self, method: str) -> list[Data]:
        return [body for name, body in self.calls if name == method]


def test_idle_poll_ignores_strangers_and_only_installs_commands_for_owner(db: Engine) -> None:
    api = Telegram()
    runner = connect(db, api, OWNER)
    api.batch = [message(1, "/start", **{"from": {"id": 123}})]
    runner.poll()
    assert {name for name, _ in api.calls} == {"getMe", "getWebhookInfo", "getUpdates"}
    api.batch = [message(2, "/start")]
    runner.poll()
    poll = api.sent("getUpdates")[-1]
    assert poll["offset"] == 2 and poll["timeout"] > 0
    assert set(poll["allowed_updates"]) == {"message", "callback_query"}
    assert api.sent("setMyCommands") == [
        {"scope": {"type": "chat", "chat_id": OWNER}, "commands": COMMANDS}
    ]
    assert api.sent("setChatMenuButton") == [
        {"chat_id": OWNER, "menu_button": {"type": "commands"}}
    ]
    (view,) = api.sent("sendMessage")
    assert view["chat_id"] == OWNER and "Ink on Toast" in view["text"]
    data = choice(view, "Новое исследование")
    api.batch = [callback(3, data), message(4, "Роботы")]
    runner.poll()
    assert len(api.sent("setMyCommands")) == 1
    assert api.sent("answerCallbackQuery") == [{"callback_query_id": "3"}]
    (edit,) = api.sent("editMessageText")
    assert edit["message_id"] == 203 and "Поисковик" in edit["text"]
    assert "принят" in api.sent("sendMessage")[-1]["text"]
    assert len(research.requests(db, 2)) == 1


def test_already_installed_webhook_is_never_deleted(db: Engine) -> None:
    api = Telegram()
    api.webhook = "https://example.test/private"
    with pytest.raises(ApiError, match="409"):
        connect(db, api, OWNER)
    assert {method for method, _ in api.calls} <= {"getMe", "getWebhookInfo"}


def test_rejected_icons_retry_with_unicode_and_a_stale_click_does_not_edit(db: Engine) -> None:
    api = Telegram()
    runner = connect(db, api, OWNER)
    api.fail["sendMessage"] = ApiError(400)
    api.batch = [message(1, "Запасной вариант")]
    runner.poll()
    original, simple = api.sent("sendMessage")
    assert original["reply_parameters"]["message_id"] == 1
    assert "icon_custom_emoji_id" in str(original) and "icon_custom_emoji_id" not in str(simple)
    click = choice(original, "Исследовать")
    api.fail["editMessageText"] = ApiError(400, uneditable=True)
    api.batch = [callback(2, click), callback(3, click)]
    runner.poll()
    assert "Поисковик" in api.sent("sendMessage")[-1]["text"]
    assert "text" in api.sent("answerCallbackQuery")[-1]
    assert len(api.sent("editMessageText")) == 1


def test_committed_request_survives_ambiguous_send_failure_and_restart(
    db: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    api = Telegram()
    runner = connect(db, api, OWNER)
    api.fail["sendMessage"] = ApiError(0)
    update = message(41, "/research private-keywords")
    api.batch = [update]
    with caplog.at_level(logging.INFO):
        runner.poll()
        restarted = connect(db, api, OWNER)
        api.batch = [update]
        restarted.poll()
    assert api.sent("getUpdates")[-1]["offset"] == 42
    assert len(api.sent("sendMessage")) == len(research.requests(db, 2)) == 1
    assert "private-keywords" not in caplog.text


def test_write_failure_does_not_ack_the_update(
    db: Engine, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    api = Telegram()
    runner = connect(db, api, OWNER)
    update = message(23, "/research sensitive")
    api.batch = [update]

    def fail(*args: Any, **kwargs: Any) -> None:
        raise OperationalError("sensitive", {}, RuntimeError("private"))

    with monkeypatch.context() as patch:
        patch.setattr(research, "submit", fail)
        with pytest.raises(OperationalError):
            runner.poll()
    assert "принят" not in api.sent("sendMessage")[-1]["text"]
    assert not research.requests(db, 1)
    assert "sensitive" not in caplog.text
    assert Bot(db, BOT, OWNER, "toast_test_bot").offset() == 0
    api.batch = [update]
    runner.poll()
    assert len(research.requests(db, 2)) == 1


def test_rate_limit_waits_before_retrying_only_the_response(db: Engine) -> None:
    api = Telegram()
    delays: list[int] = []

    def wait(delay: int) -> bool:
        delays.append(delay)
        return False

    runner = Runner(Bot(db, BOT, OWNER, "toast_test_bot"), api, wait=wait)
    api.fail["sendMessage"] = ApiError(429, retry_after=3)
    api.batch = [message(17, "/research Термометр")]
    runner.poll()
    assert delays == [3]
    assert len(api.sent("sendMessage")) == 2
    assert len(research.requests(db, 2)) == 1


def test_late_caption_in_the_same_batch_needs_no_description(db: Engine) -> None:
    api = Telegram()
    runner = connect(db, api, OWNER)
    api.batch = [
        message(1, media_group_id="g", photo=[{}]),
        message(2, media_group_id="g", photo=[{}], caption="Схема датчика"),
        message(3, media_group_id="g", photo=[{}]),
    ]
    runner.poll()
    (sent,) = api.sent("sendMessage")
    assert "Пост сохранён" in sent["text"]
    assert runner.bot.offset() == 4


def test_foreign_album_caption_cannot_replace_the_owners_description(db: Engine) -> None:
    api = Telegram()
    runner = connect(db, api, OWNER)
    api.batch = [
        message(1, media_group_id="group", video={}),
        message(2, "", media_group_id="group", caption="Чужое", **{"from": {"id": 121}}),
    ]
    runner.poll()
    (sent,) = api.sent("sendMessage")
    assert "описание" in sent["text"]
