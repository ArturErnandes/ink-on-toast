"""Fictional Telegram updates and clicks through the same boundary as long polling."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine

from bot.service import Bot, Reply
from bot.ui import Data, render

OWNER = 6_000_000_001
BOT = 7_000_000_002
PRIVATE = {"id": OWNER, "type": "private"}


def message(n: int, text: str = "", **fields: Any) -> Data:
    payload: Data = {"from": {"id": OWNER}, "chat": PRIVATE, "message_id": n}
    if text:
        payload["text"] = text
    return {"update_id": n, "message": {**payload, **fields}}


def callback(n: int, data: str, **fields: Any) -> Data:
    return {
        "update_id": n,
        "callback_query": {
            "id": str(n),
            "data": data,
            "from": {"id": OWNER},
            "message": {"message_id": 200 + n, "chat": PRIVATE, "from": {"id": BOT}},
            **fields,
        },
    }


def keyboard(view: Data) -> list[Data]:
    return [b for row in view["reply_markup"]["inline_keyboard"] for b in row]


def choice(view: Data, label: str) -> str:
    for b in keyboard(view):
        if b["text"] == label:
            return str(b["callback_data"])
    raise AssertionError(f"Missing {label} in {view}")


class Chat:
    def __init__(self, db: Engine) -> None:
        self.db = db
        self.now = datetime(2026, 12, 1, 10, tzinfo=UTC)
        self.n = 0
        self.view: Data = {}

    def bot(self) -> Bot:
        return Bot(self.db, BOT, OWNER, "toast_test_bot")

    def receive(self, update: Data) -> Reply | None:
        self.n = update["update_id"]
        return self.bot().consume(update, self.now)

    def show(self, update: Data) -> Data:
        reply = self.receive(update)
        assert reply is not None and reply.screen is not None
        self.view = render(reply.screen, reply.token)
        return self.view

    def say(self, text: str = "", **fields: Any) -> Data:
        return self.show(message(self.n + 1, text, **fields))

    def tap(self, label: str, view: Data | None = None) -> Data:
        return self.show(callback(self.n + 1, choice(view or self.view, label)))
