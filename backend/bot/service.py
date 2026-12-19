"""One transaction per Telegram update. No network I/O during the transaction."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe

from sqlalchemy import Engine, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session

from common.telegram import Cursor, Dialog
from news import NewsError

from .desk import Desk
from .ui import Data, Screen

DIALOG_LIFETIME = timedelta(hours=24)
# Telegram may choose a new, lower update_id after a week of silence.
CURSOR_LIFETIME = timedelta(days=6)
STALE = "Кнопка больше не действует. Можно начать заново через /start."


@dataclass(frozen=True)
class Reply:
    screen: Screen | None = None
    token: str = ""
    callback_id: str = ""
    edit_id: int | None = None
    reply_to: int | None = None
    notice: str = ""


@dataclass(frozen=True)
class Bot:
    db: Engine
    bot_id: int
    owner: int
    username: str

    def offset(self, now: datetime | None = None) -> int:
        """Run before long polling, including at startup and during idle periods."""
        now = now or datetime.now(UTC)
        with Session(self.db) as session, session.begin():
            session.execute(delete(Dialog).where(Dialog.expires_at <= now))
            cursor = session.get(Cursor, self.bot_id)
            if cursor and cursor.updated_at + CURSOR_LIFETIME > now:
                return cursor.offset
            return 0

    def authorized(self, update: Data) -> bool:
        query = update.get("callback_query")
        message = (query if query else update).get("message") or {}
        chat = message.get("chat") or {}
        sender = (query or message).get("from") or {}
        if (
            sender.get("id") != self.owner
            or sender.get("is_bot")
            or chat.get("type") != "private"
            or chat.get("id") != self.owner
            or "business_connection_id" in message
            or "sender_chat" in message
            or not message.get("message_id")
        ):
            return False
        if query:
            return bool(query.get("id") and message.get("from", {}).get("id") == self.bot_id)
        if "via_bot" in message and "forward_origin" not in message:
            return False
        return any(
            field in message
            for field in (
                "text",
                "caption",
                "forward_origin",
                "photo",
                "video",
                "audio",
                "document",
                "video_note",
                "voice",
                "sticker",
                "animation",
                "media_group_id",
            )
        )

    def consume(self, update: Data, now: datetime | None = None) -> Reply | None:
        now = now or datetime.now(UTC)
        number = update["update_id"]
        with Session(self.db) as session, session.begin():
            session.execute(
                insert(Cursor)
                .values(bot_id=self.bot_id, offset=0, updated_at=now)
                .on_conflict_do_nothing()
            )
            cursor = session.get_one(Cursor, self.bot_id, with_for_update=True)
            if number < cursor.offset and cursor.updated_at + CURSOR_LIFETIME > now:
                return None
            cursor.offset, cursor.updated_at = number + 1, now
            if not self.authorized(update):
                return None
            session.execute(delete(Dialog).where(Dialog.expires_at <= now))
            desk = Desk(session, self.bot_id, self.owner, self.username)
            try:
                with session.begin_nested():
                    return self._route(desk, update, now)
            except (NoResultFound, NewsError):
                if query := update.get("callback_query"):
                    return Reply(callback_id=query["id"], notice=STALE)
                return Reply(Screen("Не удалось сохранить изменения.", "Нужно проверить данные."))

    def _route(self, desk: Desk, update: Data, now: datetime) -> Reply | None:
        session = desk.session
        owned = select(Dialog).where(Dialog.bot_id == self.bot_id, Dialog.owner_id == self.owner)
        prompt = session.scalar(owned.where(Dialog.prompt.is_not(None)))
        query = update.get("callback_query")
        expires = now + DIALOG_LIFETIME
        callback_id = ""
        edit_id = reply_to = None
        if query:
            callback_id = query["id"]
            match = re.fullmatch(r"([A-Za-z0-9_-]{16}):([0-9]{1,2})", query.get("data") or "")
            if not match:
                return Reply(callback_id=callback_id, notice=STALE)
            dialog = session.scalar(owned.where(Dialog.token == match[1]).with_for_update())
            index = int(match[2])
            if not dialog or index >= len(dialog.actions):
                return Reply(callback_id=callback_id, notice=STALE)
            screen = desk.action(dialog.actions[index], dialog)
            if screen and screen.draft is not None:
                expires = dialog.expires_at
            session.delete(dialog)
            edit_id = query["message"]["message_id"]
        else:
            message = update["message"]
            screen = desk.message(message, prompt)
            if screen and screen.draft:
                reply_to = message["message_id"]
        if screen is None:
            return None
        if prompt and prompt not in session.deleted:
            session.delete(prompt)
        token = token_urlsafe(12)
        if screen.rows:
            session.add(
                Dialog(
                    token=token,
                    bot_id=self.bot_id,
                    owner_id=self.owner,
                    actions=screen.actions(),
                    prompt=screen.prompt,
                    draft=screen.draft,
                    origin_id=screen.origin_id,
                    expires_at=expires,
                )
            )
        return Reply(screen, token, callback_id, edit_id, reply_to)
