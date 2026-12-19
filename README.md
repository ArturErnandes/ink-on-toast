# ink-on-toast
An illustrated newspaper made on your Raspberry Pi. Collect news, send ideas through Telegram, and prepare checked PDF editions for archiving and printing.

## Your news registry

Each installation starts with **no topics and no sources**. PostgreSQL keeps your
settings across upgrades. Running `news init` by itself only reports source counts.

On a fresh installation, copy `.env.example` to `.env` and set a private
`POSTGRES_PASSWORD`. From the project directory, prepare the database and CLI.

```sh
docker compose build news migrate
docker compose up -d --wait postgres
docker compose run --rm --no-deps -T migrate
```

Add a topic and a feed. Replace the sample name and URL with your own.

```sh
docker compose run --rm --no-deps news topic add lab "Research"
docker compose run --rm --no-deps news source add-feed reports "Lab reports" https://lab.example/rss lab
```

To add several entries at once, save a private JSON file outside the checkout.
The following example uses placeholders. Telegram channels are registered only.
The collector skips them. You can also manage this registry in the Telegram bot.

```json
{
  "topics": {"lab": "Research"},
  "sources": [
    {"key": "reports", "name": "Lab reports", "url": "https://lab.example/rss", "topics": ["lab"]}
  ],
  "channels": [{"username": "sample_channel", "topic": "lab", "priority": 10}]
}
```

```sh
docker compose run --rm --no-deps -T news init --stdin < "$HOME/news-registry.json"
```

All three sections are optional. Use public HTTPS RSS or Atom feeds. The default
`kind` is `feed`. Specialised readers also accept `github`, `hn`, `hf-daily`,
`hf-trending`, `hf-models`, `meta` and `anthropic`. Priority ranges from 0 to 100.
The import adds missing entries in one transaction. It skips existing topic
keys, source keys and URLs, preserving your edits and collection history.
Use `news topic set` or `news source set` to change an existing entry.

Run `sh tests/check_news.sh` to check a fresh registry in a temporary database.
To fetch a day of news there, run `sh tests/check_news.sh --live "$HOME/news-registry.json"`.
Both checks discard their data on exit and leave your regular database untouched.


## Private Telegram bot

The optional `bot` service uses long polling. It needs outbound HTTPS and PostgreSQL.
It has no host mounts, public port, CUPS connection or Telegram user session.
One database serves one owner. Changing the owner ID grants access to the same library.

### Check before connecting

Run `sh tests/check_bot.sh` in the project directory. This builds a small test image,
checks migrations and exercises the dialogues with simulated Telegram updates. It uses
an isolated, temporary PostgreSQL database and ignores the local `.env`. The build
may download dependencies. Look for `BOT OK` before cleanup.

### Start on the Pi

Create a bot in [BotFather](https://t.me/BotFather). On the Pi, edit the existing
`.env` in place, keeping the database settings. Set `TELEGRAM_BOT_TOKEN` to the
BotFather token and `TELEGRAM_OWNER_ID` to your positive numeric Telegram user ID.
Only that user's private chat can issue commands. Keep the file private
(`chmod 600 .env`). Avoid sharing its contents or the output of `docker compose config`.

The default `TELEGRAM_CUSTOM_EMOJI=1` uses [Ink on Toast](https://t.me/addemoji/InkOnToast).
Choose `0` for Unicode icons. The bot also retries a rejected custom message with
standard icons. See [Telegram's button documentation](https://core.telegram.org/bots/api#inlinekeyboardbutton)
for custom emoji availability.

Run the following commands on the Pi. Prefix Docker commands with `sudo` if needed.

```sh
docker compose --progress plain build bot migrate
docker compose up -d --wait postgres
docker compose run --rm --no-deps -T migrate
docker compose run --rm --no-deps -T bot --check
docker compose up -d --no-deps bot
docker compose logs --tail 30 bot
```

The migration preserves existing registry entries. `--check` validates the schema
and the format of supplied settings without contacting Telegram. With both bot
settings empty it checks the database alone. The final `up` connects the bot.
Use one running instance per token. An existing webhook or a second poller can
cause a conflict. The bot never deletes a webhook. Stop it with `docker compose stop bot`.

### In the private chat

Send `/start`. The Telegram menu contains `/start` and `/research`. Navigation
buttons appear under messages. A fresh registry starts with **Создать тему**.

| Input | Result |
| --- | --- |
| A forward, caption or bare HTTPS link | A priority candidate in **Материалы**. The editor can still skip it. Add a separate comment, change priority or remove the card from selection. |
| Text | **В редакцию** saves an idea. **Исследовать** asks for confirmation. **Отмена** discards the draft. |
| `/research` followed by a topic | The bot confirms a saved request with a number. A separate **Запросы** screen lists active requests and offers cancellation. Typing “поищи…” requires confirmation. |
| **Темы** and **Источники** | Manage the same registry as the news CLI. Use a public RSS or Atom HTTPS address or a channel's `@username`. A source can have several topics. |
| **Статус** or `/status` | See active feeds, materials for review and queued requests. The latest archived edition and the latest print record can refer to different issue numbers. The bot never queries the printer. |

The bot keeps text, captions and available public post links. It never downloads media.
An album forms one card. A post without text or a public link needs a description.
Another forward of the same public post opens the existing card. **Убрать** hides a
card from selection and **Вернуть** restores it. The record remains in PostgreSQL.

Pending choices survive restarts for 24 hours. Accepting or cancelling deletes the draft
in the same transaction. Expired choices are rejected and cleaned up on startup and during polling.
**Отмена** returns to the main menu from a text choice or a new research request.
When editing a topic or a material's comment, it returns to the original card.
The command `/cancel` follows the same navigation for an active text prompt. Without
a prompt it discards only the latest unresolved text and opens the main menu.
This cleanup does not erase Telegram history or database backups.

Research uses only explicitly submitted text. The bot queues it locally for future
work. This service does not run searches, process posts with AI, read channel history,
or start publication or printing.
