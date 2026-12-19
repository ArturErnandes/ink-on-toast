"""Route only owner-authored commands and actions from the stored keyboard."""

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from common.news import Topic
from common.telegram import Dialog, MaterialKey

from . import catalog, materials, requests
from .status import status
from .ui import MAIN, Button, Data, Line, Screen, home


@dataclass
class Desk:
    session: Session
    bot_id: int
    owner: int
    username: str

    def delivery(self, number: int) -> str:
        return f"telegram:{self.bot_id}:{self.owner}:{number}"

    def message(self, message: Data, prompt: Dialog | None) -> Screen | None:
        text = (message.get("text") or message.get("caption") or "").strip()
        number = int(message["message_id"])
        if re.search(r"[\x00\ud800-\udfff]", text):
            return Screen(
                "Не удалось прочитать текст",
                "Можно прислать его ещё раз без форматирования.",
                rows=[[MAIN]],
            )
        if "forward_origin" in message or "text" not in message:
            # A caption or forwarded slash command is always editorial content.
            original = materials.public_original(message)
            group = message.get("media_group_id")
            album = materials.digest(f"{self.bot_id}:{self.owner}:album:{group}") if group else None
            if text or original:
                return materials.save(
                    self.session, "post", text, self.delivery(number), url=original, album=album
                )
            describe = "describe:" + (album or "")
            if album and (
                self.session.get(MaterialKey, album) or (prompt and prompt.prompt == describe)
            ):
                return None
            return Screen(
                "О чём этот материал?",
                [
                    "У поста нет текста или публичной ссылки. Нужно короткое описание.",
                    "",
                    Line("Фото и видео не скачиваются.", style="note"),
                ],
                "paper",
                [[requests.CANCEL]],
                prompt=describe,
            )
        if not text:
            return Screen(
                "В сообщении нет текста", "Можно прислать вопрос или ссылку.", rows=[[MAIN]]
            )
        if text.startswith("/"):
            parts = text.split(maxsplit=1)
            command, _, target = parts[0].lower().partition("@")
            if target and target != self.username.lower():
                return None
            if command in ("/start", "/menu"):
                return self.home()
            if command == "/status":
                return status(self.session)
            if command == "/cancel":
                return self.cancel(prompt)
            if command == "/research":
                if len(parts) == 1:
                    return requests.new()
                return requests.submit(self.session, self.delivery(number), parts[1])
            return Screen(
                "Неизвестная команда", "Список основных команд есть в «Меню».", rows=[[MAIN]]
            )
        if prompt and prompt.prompt:
            mode, _, arg = prompt.prompt.partition(":")
            if mode == "research":
                return requests.submit(self.session, self.delivery(number), text)
            if mode in ("address", "name_topic"):
                return catalog.input_text(self.session, mode, arg, text, prompt.draft)
            if mode == "comment":
                return materials.action(self.session, mode, int(arg), text)
            if mode == "describe":
                return materials.save(
                    self.session, "post", text, self.delivery(number), album=arg or None
                )
        if url := materials.link(text):
            return materials.save(self.session, "link", "", self.delivery(number), url=url)
        if re.match(r"^поищи(?:\s|,|$)", text, re.I):
            return requests.confirm(text, number)
        return Screen(
            "Что сделать с текстом?",
            icon="comment",
            rows=[
                [
                    Button("В редакцию", "idea", "paper"),
                    Button("Исследовать", "confirm", "research"),
                ],
                [requests.CANCEL],
            ],
            draft=text,
            origin_id=number,
        )

    def cancel(self, prompt: Dialog | None) -> Screen | None:
        if prompt:
            # Reuse the input screen's cancel destination, never a write action.
            if len(prompt.actions) == 1 and prompt.actions[0].partition(":")[0] in (
                "card",
                "topic",
                "topics",
                "sources",
                "choose_topic",
            ):
                return self.action(prompt.actions[0], prompt)
            return self.home()
        latest = self.session.scalar(
            select(Dialog)
            .where(
                Dialog.bot_id == self.bot_id,
                Dialog.owner_id == self.owner,
                Dialog.draft.is_not(None),
                Dialog.origin_id.is_not(None),
            )
            .order_by(Dialog.origin_id.desc())
            .limit(1)
        )
        if latest:
            self.session.delete(latest)
        return self.home()

    def home(self) -> Screen:
        return home(empty=self.session.scalar(select(Topic.key).limit(1)) is None)

    def action(self, route: str, dialog: Dialog) -> Screen | None:
        mode, _, arg = route.partition(":")
        if mode == "status":
            return status(self.session)
        if mode in ("home", "cancel"):
            return self.home()
        if mode == "research":
            return requests.new()
        if mode == "requests":
            return requests.listing(self.session, int(arg or 0))
        if mode in ("request", "stop_request", "cancel_request"):
            return requests.detail(self.session, int(arg), mode)
        if mode == "materials":
            return materials.listing(self.session, int(arg or 0))
        if mode in ("card", "restore", "comment", "priority", "normal", "remove"):
            return materials.action(self.session, mode, int(arg))
        if dialog.draft and dialog.origin_id:
            if mode == "confirm":
                return requests.confirm(dialog.draft, dialog.origin_id)
            key = self.delivery(dialog.origin_id)
            if mode == "submit":
                return requests.submit(self.session, key, dialog.draft)
            if mode == "idea":
                return materials.save(self.session, "idea", dialog.draft, key)
        return catalog.action(self.session, mode, arg, dialog) or Screen(
            "Это меню устарело", "Можно открыть главное меню заново.", rows=[[MAIN]]
        )
