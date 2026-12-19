"""Render Telegram screens. Only the title and the icon use HTML."""

from dataclasses import dataclass, field
from html import escape
from typing import Any

type Data = dict[str, Any]

# Public artwork from https://t.me/addemoji/InkOnToast
ICONS = {
    "signature": ("5274194971627400747", "🍞"),
    "research": ("5276304028203003905", "🔎"),
    "paper": ("5276125211534601795", "📰"),
    "comment": ("5276080294766620978", "✏️"),
    "topics": ("5276033406608650611", "🏷️"),
    "sources": ("5276147820242447437", "📡"),
    "queue": ("5273761983089389269", "📋"),
    "status": ("5276350297885688063", "📊"),
    "star": ("5274013427654765810", "⭐"),
    "toast": ("5273911366346912559", "🏠"),
}
COMMANDS = [
    {"command": "start", "description": "Главное меню"},
    {"command": "research", "description": "Новое исследование"},
]


@dataclass(frozen=True)
class Button:
    label: str
    action: str
    icon: str = ""


type Rows = list[list[Button]]


@dataclass
class Screen:
    title: str
    body: str = ""
    icon: str = ""
    rows: Rows = field(default_factory=list)
    prompt: str | None = None
    draft: str | None = None
    origin_id: int | None = None

    def actions(self) -> list[str]:
        return [button.action for row in self.rows for button in row]


MAIN = Button("Главное меню", "home", "toast")
NEW_REQUEST = Button("Новое исследование", "research", "research")
MATERIALS = Button("Материалы", "materials", "paper")
REQUESTS = Button("Запросы", "requests", "queue")
NEW_TOPIC = Button("Создать тему", "new_topic", "topics")


def home(*, empty: bool) -> Screen:
    if empty:
        return Screen(
            "Ink on Toast",
            "С какой темы начать?\nК каждой теме можно добавить ленты и каналы.",
            "signature",
            [[NEW_TOPIC], [NEW_REQUEST], [MATERIALS, REQUESTS]],
        )
    return Screen(
        "Ink on Toast",
        "Пересланные посты и идеи получают приоритет при отборе.",
        "signature",
        [
            [NEW_REQUEST],
            [MATERIALS],
            [Button("Темы", "topics", "topics"), Button("Источники", "sources", "sources")],
            [REQUESTS, Button("Статус", "status", "status")],
        ],
    )


def clip(text: str, limit: int) -> str:
    """Allow for astral characters without splitting a surrogate pair."""
    encoded = text.encode("utf-16-le")
    if len(encoded) <= limit * 2:
        return text
    return encoded[: (limit - 1) * 2].decode("utf-16-le", "ignore").rstrip() + "…"


def render(screen: Screen, token: str, *, custom: bool = True) -> Data:
    text = f"<b>{escape(clip(screen.title, 240))}</b>"
    if screen.icon:
        emoji_id, icon = ICONS[screen.icon]
        if custom:
            icon = f'<tg-emoji emoji-id="{emoji_id}">{icon}</tg-emoji>'
        text = icon + " " + text
    if screen.body:
        text += "\n" + escape(clip(screen.body, 3800))
    result: Data = {
        "parse_mode": "HTML",
        "text": text,
        "link_preview_options": {"is_disabled": True},
    }
    keyboard: list[list[Data]] = []
    index = 0
    for row in screen.rows:
        keys: list[Data] = []
        for button in row:
            label = clip(" ".join(button.label.split()), 50)
            key = {"text": label, "callback_data": f"{token}:{index}"}
            if button.icon:
                emoji_id, icon = ICONS[button.icon]
                if custom:
                    key["icon_custom_emoji_id"] = emoji_id
                else:
                    key["text"] = icon + " " + label
            keys.append(key)
            index += 1
        keyboard.append(keys)
    if keyboard:
        result["reply_markup"] = {"inline_keyboard": keyboard}
    return result


PAGE_SIZE = 7


def pager(buttons: list[Button], route: str, page: int) -> Rows:
    """Render one page from a query limited to PAGE_SIZE + 1 rows."""
    rows = [[b] for b in buttons[:PAGE_SIZE]]
    arrows = []
    if page:
        arrows.append(Button("‹ Назад", f"{route}:{page - 1}"))
    if len(buttons) > PAGE_SIZE:
        arrows.append(Button("Далее ›", f"{route}:{page + 1}"))
    if arrows:
        rows.append(arrows)
    return rows


def back(action: str = "home") -> list[Button]:
    return [Button("Назад", action)]
