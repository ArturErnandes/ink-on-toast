# ink-on-toast
An illustrated newspaper made on your Raspberry Pi. Local AI turns news, notes, and posts you forward on Telegram into stories. The Pi lays out each issue, checks it, and prints it on your schedule.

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
The collector skips them, and bot commands are planned for a later release.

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
