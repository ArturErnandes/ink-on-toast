"""Poll as a single owner bot. Deliver replies only after the database commit."""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Event
from typing import Any

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from .api import POLL_TIMEOUT, ApiError, Client
from .service import Bot, Reply
from .ui import COMMANDS, Data, Screen, render

log = logging.getLogger("bot")


@dataclass
class Runner:
    bot: Bot
    api: Client
    custom: bool = True
    wait: Callable[[int], bool] = field(default_factory=lambda: Event().wait)
    menu_ready: bool = False
    failed_update: int | None = None

    def _post(self, method: str, **payload: Any) -> None:
        try:
            self.api.call(method, **payload)
        except ApiError as exc:
            # Only a definite rate-limit rejection is safe to retry as a new send.
            if exc.code != 429 or self.wait(exc.retry_after or 1):
                raise
            self.api.call(method, **payload)

    def _install_menu(self) -> None:
        owner = self.bot.owner
        self._post("setMyCommands", scope={"type": "chat", "chat_id": owner}, commands=COMMANDS)
        self._post("setChatMenuButton", chat_id=owner, menu_button={"type": "commands"})
        self.menu_ready = True

    def _deliver(self, reply: Reply) -> None:
        if reply.callback_id:
            values = {"callback_query_id": reply.callback_id}
            if reply.notice:
                values["text"] = reply.notice
            try:
                self._post("answerCallbackQuery", **values)
            except ApiError as exc:
                log.warning("Could not acknowledge a button (%d).", exc.code)
        if not reply.screen:
            return
        edit = reply.edit_id
        custom = self.custom
        while True:
            payload = render(reply.screen, reply.token, custom=custom)
            if reply.reply_to:
                payload["reply_parameters"] = {
                    "message_id": reply.reply_to,
                    "allow_sending_without_reply": True,
                }
            if edit:
                payload["message_id"] = edit
            try:
                self._post(
                    "editMessageText" if edit else "sendMessage", chat_id=self.bot.owner, **payload
                )
                return
            except ApiError as exc:
                if edit and exc.unchanged:
                    return
                if edit and exc.uneditable:
                    edit = None
                    continue
                if custom and exc.code == 400:
                    custom = False
                    log.warning("Retrying Telegram response with standard emoji.")
                    continue
                raise

    def _respond(self, reply: Reply) -> None:
        try:
            self._deliver(reply)
        except ApiError as exc:
            log.warning("Telegram response not confirmed (%d).", exc.code)

    def _has_caption(self, group: str, remaining: list[Data]) -> bool:
        for other in remaining:
            if not isinstance(other, dict) or not self.bot.authorized(other):
                continue
            msg = other.get("message") or {}
            if msg.get("media_group_id") == group and (msg.get("caption") or "").strip():
                return True
        return False

    def poll(self) -> None:
        updates = self.api.call(
            "getUpdates",
            offset=self.bot.offset(),
            timeout=POLL_TIMEOUT,
            limit=20,
            allowed_updates=["message", "callback_query"],
        )
        if not isinstance(updates, list):
            raise ApiError(0)
        for index, update in enumerate(updates):
            if not isinstance(update, dict) or type(update.get("update_id")) is not int:
                continue
            try:
                reply = self.bot.consume(update)
            except SQLAlchemyError:
                if self.failed_update != update["update_id"] and self.bot.authorized(update):
                    self.failed_update = update["update_id"]
                    self._respond(
                        Reply(Screen("Запись не подтверждена.", "Повторю попытку автоматически."))
                    )
                raise
            self.failed_update = None
            if reply:
                group = update.get("message", {}).get("media_group_id")
                if (
                    group
                    and reply.screen
                    and (reply.screen.prompt or "").startswith("describe:")
                    and self._has_caption(group, updates[index + 1 :])
                ):
                    continue
                self._respond(reply)
                # A chat-scoped menu can only be created after the user initiates contact.
                if not self.menu_ready and reply.screen:
                    try:
                        self._install_menu()
                    except ApiError as exc:
                        log.warning("Could not install owner menu (%d).", exc.code)


def connect(db: Engine, api: Client, owner: int, *, custom: bool = True) -> Runner:
    info = api.call("getWebhookInfo")
    if not isinstance(info, dict) or info.get("url") != "":
        raise ApiError(409)
    me = api.call("getMe")
    if (
        not isinstance(me, dict)
        or not me.get("is_bot")
        or not me.get("id")
        or not me.get("username")
    ):
        raise ApiError(401)
    return Runner(Bot(db, me["id"], owner, me["username"]), api, custom=custom)
