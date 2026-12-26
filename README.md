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

## Local editor trial on the Pi

Run the experiment manually from the repository root as your normal user. The helper
uses sudo for Docker only if needed. The Pi needs 64-bit Linux, Python 3.11 or later,
curl, Docker Compose and space for the image, 3.51 GB of weights and the results.
Keep about 6 GB free before starting. No .env, pip installation or bot configuration
is required. This experiment never publishes or prints.

```sh
sh tests/check_llm.sh prepare
sh tests/check_llm.sh probe
```

Preparation builds the image and downloads the three Q4_K_M GGUF files into
`data/llm/models/`. The [catalogue](backend/local_llm/models.py) pins each source
revision, size and SHA-256. The candidates are
[Qwen2.5 1.5B Instruct](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF),
[QVikhr 3 1.7B Instruction](https://huggingface.co/Vikhrmodels/QVikhr-3-1.7B-Instruction-noreasoning-GGUF)
and [Qwen3.5 2B](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF).
Repeat `prepare` to resume an interrupted transfer. A failed digest check blocks
loading. Inspect and move aside any damaged final file before retrying.
Use `sh tests/check_llm.sh check` for the build and isolation check alone.

The probe starts each model separately in an offline container. Its only bind mounts
are the read-only model directory and `data/llm/results/`. Compose requests a
2400 MiB limit. A kernel without memory cgroups can ignore it. The service has
no ports or dependencies. Each model sees one group of headlines and one
pair of invented sources. Look for `LLM PROBE OK` and the combined remaining time.
This estimate excludes verification and restarts and can change with answer length.

### Compare the three models

```sh
sh tests/check_llm.sh start
sh tests/check_llm.sh status
tail -f data/llm/results/progress.log
```

`start` launches a detached container named `ink-llm-trial`. Closing SSH or stopping
`tail` does not stop it. Use `sh tests/check_llm.sh run` instead for an attached trial.
After an interruption, rerun the same command to resume at the next unsaved request.
One trial can run at a time. The default series uses three CPU threads, one server
slot and 2048 tokens of total context. To try a different series on one finalist,
use `sh tests/check_llm.sh run --model vikhr --threads 4 --context 4096`.
Use `--name second` on both commands for a fresh series with the same settings.

Each model gets 25 groups of eight headlines and 12 writing tasks, including the two
requests from the probe. The first 40 headlines are a subset of 200 chosen from
1,257 synthetic cards using known event keys. This tests coverage on a labelled
fixture. Production clustering and live sources are outside the trial. The 12
bilingual writing cases are independent of the selection results, so each writer
gets the same evidence. Two cases call for abstention.

On completion, check `data/llm/results/t3-c2048/` for the default series.

- `blind.html` contains all 36 variants with the model order shuffled per story.
  Copy it to your computer, open it locally, compare the sources, rate the texts and
  then reveal the models. Ratings stay in the browser when local storage is available.
- `report.md` includes measured timings, time estimates, memory, temperature where
  available, selection coverage, invalid responses and abstentions.
- `checkpoint.json` holds answers, model identities, metrics and progress. Keep it
  private and unchanged for resume. It is saved after each response.

`LLM RUN OK` means all responses passed structural validation. Check claims and
Russian prose by hand before choosing a model. Invalid responses stay visible as
failures, with exit code 2 after the run. Startup or transport failures exit with
code 1 and can be retried. `progress.log` contains no prompts or generated copy.

### Stage two · compare Russian writing

Run these commands on the Pi for a standalone comparison. If a viewer launches the
trial for you, run only the preparation command here.

```sh
sh tests/check_llm.sh prepare --suite writing
sh tests/check_llm.sh start --suite writing --name writing-01
sh tests/check_llm.sh status
```

Preparation verifies and reuses the same Qwen3.5 2B Q4_K_M file as the first trial.
It adds [RuadaptQwen3 4B Instruct](https://huggingface.co/RefalMachine/RuadaptQwen3-4B-Instruct-GGUF)
and [Qwen3.5 4B](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF), both Q3_K_S.
Budget about 3.98 GB of downloads with the control already present, or 5.26 GB
for all three. Keep at least 512 MiB extra free for results and allow space for
the Docker image. Run `prepare --suite writing` again after a transfer interruption.

The three writers run sequentially with three CPU threads, a 2048-token context,
one request at a time and a microbatch of 128. All three get the same revised
prompt, the original 12 pairs of fictional sources and six new pairs. The control
produces fresh answers. Headline selection and live news are excluded. The optional
`probe --suite writing --name writing-01` covers two of the 18 cases per writer.
Use the same suite and name to continue after a probe or interruption. Use a new
name for an independent trial. Leave the original series in place.

The writing trial checks Linux memory counters every two seconds independently
of Docker. The helper sets the container limit to 2560 MiB with no additional
swap allowance. Each writer has a separate budget for the server's peak RSS
plus the trial runner's current RSS. The startup check reserves another 768 MiB.

| Writer | RSS budget | Minimum available RAM before loading |
|---|---:|---:|
| Qwen3.5 2B, RuadaptQwen3 4B | 2400 MiB | 3168 MiB |
| Qwen3.5 4B | 2560 MiB | 3328 MiB |

The monitor stops inference if the budget is exceeded, available RAM falls
below 768 MiB, or required counters disappear. It also stops after 10 seconds of sustained
system swap traffic of at least 1 MiB/s or 64 major server page faults/s during
generation. It cannot prevent a sudden out-of-memory kill between samples.
If stopped, check the log and available RAM before resuming. To resume a series
that hit the previous 2400 MiB cap on Qwen3.5 4B, rebuild with
`sh tests/check_llm.sh check --suite writing` and repeat the original launch
with the same series name. This keeps the saved responses and blind review
order without downloading the weights again.

In `data/llm/results/writing-01/`, open `blind.html` first. Compare the original
12 stories, then the six new ones, before revealing the writers. Look for unsupported
claims, missing qualifiers, wrong units, weak attribution and unnatural Russian.
The two groups are scored separately. `report.md` gives performance, refusals,
format errors and hints for manual checks. Hints can miss errors or flag a valid
paraphrase. `memory.csv` records Unix time, model, current and peak server RSS,
combined RSS, available RAM, swap traffic and major page faults per second.

### Stage three · compare a single request with a reviewed draft

This offline experiment uses Qwen3.5 4B Q3_K_S for both methods. It keeps the
stage-two thread count, context, microbatch and memory guard. Allow at least
3328 MiB of available RAM before loading. No database or credentials are required.

With the stage-two weights and results already on the Pi, rebuild the image and
start a separate series. If a viewer starts the run, use just the first command.

```sh
sh tests/check_llm.sh check --suite editorial
sh tests/check_llm.sh start --suite editorial --name editorial-01 --baseline writing-01
sh tests/check_llm.sh status
```

The first launch reads the 18 valid Qwen3.5 4B responses in
`data/llm/results/writing-01/checkpoint.json` after checking the model,
engine, settings and workload. It copies them into the new checkpoint and
leaves the earlier series intact. A missing or incompatible baseline stops
the run. Six new fictional source pairs get both methods from scratch.

On a fresh Pi, use `sh tests/check_llm.sh prepare --suite editorial` to obtain
only the 4B model. Omit `--baseline writing-01` to generate all 24 controls.
Use a new name starting with `editorial-` for each independent run. An optional
`probe` with the same options covers two pairs that count towards the full run.
Repeat the original launch command after an interruption. Only the unfinished
request and the remaining work need to run.

The writer receives selected verbatim passages with source IDs. A fresh request
to the same model checks the draft against both originals. An empty selection
skips the story. A fixable draft gets one revision and a fresh check. A rejected
draft stays out of the result. Format failures are counted separately. The
model never receives the expected editorial decision or the control answer.
The estimated time left varies with the number of skips and revisions.

Read the files under `data/llm/results/editorial-01/` in this order.

1. In `blind.html`, grade the two shuffled versions of each story before revealing
   the methods. The 18 familiar cases and six new ones have separate scores.
2. In `audit.html`, inspect selected passages, drafts, citations, reviewer comments
   and revisions. The same model can repeat its own factual mistakes.
3. Use `report.md` for changes in abstentions, format errors, timing and memory.
   The run time excludes reused requests. The method comparison includes the
   original control times. `memory.csv` records the same counters as stage two.

### Stage four · compare two reviewers on the same drafts

This offline trial keeps the writer, Qwen3.5 4B Q3_K_S weights and memory guard
from stage three. It uses fictional stories only. Keep the completed
`editorial-01/checkpoint.json` on the Pi. The HTML reports alone cannot resume a trial.

Run the first command to build the image and validate the previous series.
If a viewer starts the trial, skip the second command.

```sh
sh tests/check_llm.sh check --suite factcheck --baseline editorial-01
sh tests/check_llm.sh start --suite factcheck --name factcheck-01 --baseline editorial-01
sh tests/check_llm.sh status
```

The first command reads all 24 controls without starting inference or creating a
new checkpoint. `CONTROL OK` shows the number of drafts and historical errors.
An old reviewer format error is a valid outcome when the original draft is intact.
An empty selection skips the story for both methods. A missing step, damaged
draft or incompatible model configuration stops the import.

On first start, the runner copies the selections, original drafts and previous
review steps into `data/llm/results/factcheck-01/`. It leaves earlier runs untouched.
Only the new reviewer runs on those 24 stories. On eight new pairs, the two
reviewers share a single selection and first draft. Each can revise that draft
once. The new reviewer sees neither the earlier review and revision nor the
answer key. It checks the event separately from the headline and each sentence,
cites source fragments by letter and returns a fixed issue code for each part.
Numbers, references and basic format also have deterministic checks. A remaining
issue after one revision and a fresh check puts the story on hold.

To try two pairs first, use `probe` in place of `start` with the same options.
Repeat the start command after an interruption. The runner restores the last
saved request and the blind order from the new checkpoint. It only needs the
original folder on first import. Use a different `factcheck-` name for a fresh run.

1. Grade `blind.html` before revealing the methods. The two groups have separate
   scores. Only confirmed stories with a written response graded ready or needing
   a light edit count towards the quality goal. A correct refusal earns no writing credit.
2. Inspect `audit.html` for each decision, the shared draft, cited passages,
   issue codes and both revisions. A hold stays out of the final text.
3. Read `report.md` for coverage, missed confirmed stories, rumors, format errors,
   elapsed request time and memory. Held confirmed stories count as misses.
   The exit status and live error count exclude failures imported from stage three.
   The reader must check factual accuracy, source quality and Russian prose.
