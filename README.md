# Pick Up Ping

Pick Up Ping tells you exactly when to leave home to pick someone up from the airport. It checks the flight's live status, works out when the passenger will walk out, subtracts your drive time, and sends you a short "leave home at" message in Telegram.

## Presentation and live alert screenshot

- **Slides (PDF in this repo):** [Pick-Up-Ping-Presentation.pdf](Pick-Up-Ping-Presentation.pdf)
- **Live Google Slides deck (with embedded demo videos):** [Pick Up Ping Google Slides](https://docs.google.com/presentation/d/1kDKoX9kFGmPmSc8_zlv0kI9bor1qBrXBqvwi8p1SVfk/edit)

Real Telegram alert from a live run (`LH1113`, Madrid -> Frankfurt, driving from Römerberg 23):

![Real Telegram alert for LH1113](evidence/telegram_alert.png)

## The problem in a minute

If you drive to the airport to collect someone, you often get it wrong: you sit at arrivals for an hour because the flight is late, or you arrive after they have already walked out because it landed early. Pick Up Ping does the timing for you. You tell it the flight and where you start from, and it replies with a time to leave home. If the flight changes, it checks again and sends an update only when your leave time has changed.

## How it works

There are two ways to use it:

- **The pipeline** (`src/integration.py`): one run for one flight record, from the terminal. Good for testing and for the demo.
- **The Telegram chat bot** (`src/bot.py`): you chat with the bot in Telegram. It asks for the flight number and your address, answers with your leave time, and keeps watching the flight.

Both use the same steps:

```
flight data (AeroDataBox or a saved sample)
  -> contract 1: check the flight record        (src/input_validation.py)
  -> drive time from Google Routes               (src/routes_client.py, fallback: typed minutes)
  -> leave-home time, calculated by Python       (src/pickup_math.py)
  -> one AI step: category + short message       (src/llm_transform.py)
  -> contract 2: check the AI answer             (src/output_validation.py)
  -> contract 3: check the Telegram payload      (src/output_validation.py)
  -> duplicate check, then send to Telegram      (src/integration.py, src/telegram_client.py)
  -> evidence logs                               (evidence/)
```

**The leave-home time** is calculated by Python, never by the AI:

```
leave home = landing time + waiting time - drive time
waiting time = 40 min for bags
             + 20 min for passport control if the flight comes from outside Schengen
```

- Flight from inside Schengen: 40 minutes waiting time.
- Flight from outside Schengen: 60 minutes waiting time.
- Departure country unknown: 40 minutes, and the flight is marked "unknown".

**The AI step** only picks a category (`on_time`, `early`, `delayed`, `landed_walking_out_soon`, `cancelled`) and writes the message. It gets only the prepared facts: no home address and no keys. Its answer is checked: it must be JSON, use an allowed category, stay under 300 characters, use only times and minute numbers that Python calculated, and mention passport control for flights from outside Schengen. If the answer fails, the AI is asked once more. If it fails again, Python writes a safe message from a fixed template, so you still get your alert.

**Duplicates:** each alert has a fingerprint (idempotency key) made of the request, the flight status and the leave time. If that fingerprint is already in `evidence/sent_log.jsonl`, the alert is skipped.

### The Telegram chat bot

Start it with `python -m src.bot`. It uses Telegram long polling, so it runs on your own computer and needs no web server.

1. Send `/start`, or just send a flight number such as `LH1113` (`lh 1113` also works).
2. Send the address you will drive from. Next time you can type `same` to reuse it.
3. If the drive time cannot be worked out automatically, the bot asks how many minutes the drive takes.
4. The bot looks up the flight (today's date), works out your leave time and replies.

It looks up each flight at most three times:

1. when you send the flight and address,
2. about 60 minutes before landing,
3. about 20 minutes before your leave time.

On the second and third lookups it messages you again only if the leave time changed. `/cancel` stops the pickup you are tracking. If you send a new flight number while one is being tracked, the bot switches to the new flight.

The bot keeps your pickups in `data/pickups.json` so a restart does not lose them. That file holds addresses, so the `data/` folder is git-ignored.

## Setup

You need Python 3.9 or newer and git. The commands below are for macOS or Linux.

1. Get the code and open the project folder:

```
git clone https://github.com/armanddebeer/pickup-ping.git
```

```
cd pickup-ping
```

2. Create and activate a virtual environment:

```
python3 -m venv .venv
```

```
source .venv/bin/activate
```

3. Install the requirements:

```
pip install -r requirements.txt
```

4. Create your `.env` file from the example:

```
cp .env.example .env
```

Then open `.env` and fill in the values for these variable names:

| Variable | What it is |
|---|---|
| `FLIGHT_API_KEY` | RapidAPI key for AeroDataBox. Only needed for live flight lookups |
| `GOOGLE_MAPS_API_KEY` | Google Routes API key for the drive time. Without it, the typed drive time is used |
| `OPENAI_API_KEY` | OpenAI key for the AI step. Without it, Python's safe message is used |
| `TELEGRAM_BOT_TOKEN` | Token of your bot from @BotFather |
| `TELEGRAM_CHAT_ID` | The chat the pipeline sends to. The bot replies to whoever writes to it |

`.env` is git-ignored. Never commit it, and never paste keys or tokens into chats or issues.

## How to run it

All commands are run in the terminal, from the project folder, with `.venv` activated.

**Pipeline with a saved flight record (dry run, nothing is sent):**

```
python -m src.integration --input examples/input_valid.json --dry-run
```

**Pipeline with a trip and a saved AeroDataBox response (no flight API quota used):**

```
python -m src.integration --trip examples/trip.json --sample examples/flights/delayed.json --dry-run
```

Other saved responses: `examples/flights/on_time.json`, `landed.json`, `cancelled.json` and `schengen.json` (a flight from Madrid, inside Schengen).

**Live flight lookup** (uses AeroDataBox quota; leave out `--sample`):

```
python -m src.integration --trip examples/trip.json --dry-run
```

**Send for real** (sends one Telegram message to `TELEGRAM_CHAT_ID`): leave out `--dry-run`.

**Telegram chat bot:**

```
python -m src.bot
```

Leave it running and talk to your bot in Telegram. Press Ctrl+C to stop it.

**Single steps, for explaining the code:**

```
python -m src.input_validation examples/input_valid.json
```

```
python -m src.pickup_math examples/input_valid.json
```

```
python -m src.flight_client examples/trip.json examples/flights/delayed.json
```

## Tests

```
python -m pytest -q
```

The tests never use real keys or the network: `tests/conftest.py` sets fake keys, and the AI, Telegram and flight lookups are replaced by stand-ins.

## Failure cases and evidence

| Failure case | What happens | Where it is tested |
|---|---|---|
| Missing required field | Rejected with `missing_field: <field>` before the AI or Telegram | `tests/test_input_validation.py`, `tests/test_integration.py` |
| Invalid input type | Rejected with `invalid_type: <field>` | `tests/test_input_validation.py` |
| Value breaks a rule (bad status, time without timezone, landed without actual arrival) | Rejected with `invalid_value: <field>` | `tests/test_input_validation.py` |
| AI answer is not valid JSON, or misses a field | Retry once, then Python's safe message | `tests/test_llm_transform.py` |
| AI invents a time or a number of minutes, picks a wrong category, writes too long, or forgets passport control | Same: retry once, then the safe message | `tests/test_llm_transform.py`, `tests/test_integration.py` |
| AI service unavailable | Same: the safe message is used | `tests/test_llm_transform.py` |
| Telegram fails | Retries after 1, 2 and 4 seconds on timeouts, 429 and 5xx; result `failed`; nothing written to the sent log, so it can be retried | `tests/test_telegram_client.py`, `tests/test_integration.py` |
| Duplicate input | `duplicate_skipped`, no AI call, nothing sent | `tests/test_integration.py` |
| Flight API fails or flight not found | `rejected` with `source_failed: ...`; the bot replies with a friendly message | `tests/test_flight_client.py`, `tests/test_bot.py` |
| Drive time lookup fails | The typed drive time is used; the bot asks for it if there is none | `tests/test_bot.py` |

Evidence is in `evidence/`:

- `evidence/telegram_alert.png`: screenshot of a real Telegram alert from a live run (`LH1113`).
- `evidence/sent_log.jsonl`: one line per message Telegram accepted (the successes). It is also the list used for the duplicate check.
- `evidence/run_log.jsonl`: one line per pipeline run, with the outcome, error type, request ID and time (UTC). Failures and handled failures have `"is_failure": true`:
  - `rejected`: bad input, bad payload or flight lookup failed
  - `duplicate_skipped`: the same alert was already sent
  - `failed`: Telegram did not accept the message
  - `dry_run_with_fallback` or `sent_with_fallback`: the AI failed twice and Python wrote the message

  The run log never stores home addresses, message texts, keys or tokens. The run logging is tested in `tests/test_run_log.py`.

To see the failures yourself, without sending anything:

```
python -m src.integration --input examples/input_invalid.json --dry-run
```

```
python -m src.integration --input examples/input_valid.json --dry-run
```

The first is rejected. The second is `duplicate_skipped`, because that alert was already sent on 14 December and is in `evidence/sent_log.jsonl`. Then look at the log:

```
cat evidence/run_log.jsonl
```

## Examples

| File | What it shows |
|---|---|
| `examples/input_valid.json` | A valid flight record (contract 1) |
| `examples/input_invalid.json` | A flight record that contract 1 rejects |
| `examples/trip.json` | A trip: flight number, date and home address, used with `--trip` |
| `examples/flights/*.json` | Saved AeroDataBox responses: on time, delayed, landed, cancelled, Schengen |
| `examples/llm_response.json` | A real AI answer that passed contract 2 |
| `examples/output_record.json` | The Telegram payload for that message (contract 3). `chat_id` is a placeholder |

## File map

```
pickup-ping/
|-- README.md                 this file
|-- Pick-Up-Ping-Presentation.pdf  final 10-slide presentation deck (PDF)
|-- agents.md                 instructions for coding agents working on the repo
|-- contracts.md              input, AI and output contracts, and trust boundaries
|-- requirements.txt
|-- .env.example              variable names only, no values
|-- src/
|   |-- input_validation.py   contract 1: checks the flight record
|   |-- flight_client.py      gets the flight from AeroDataBox or a saved sample
|   |-- routes_client.py      drive time from Google Routes, with typed fallback
|   |-- pickup_math.py        leave-home time and the Schengen passport rule
|   |-- llm_transform.py      the AI step, retry and safe fallback message
|   |-- output_validation.py  contract 2 (AI answer) and contract 3 (Telegram payload)
|   |-- telegram_client.py    sends to Telegram with retries
|   |-- integration.py        runs the whole pipeline and writes the evidence logs
|   `-- bot.py                the Telegram chat bot (long polling)
|-- examples/                 sample inputs, flight responses, AI response, output record
|-- evidence/                 telegram_alert.png, sent_log.jsonl, and run_log.jsonl
|-- tests/                    pytest tests, including every failure case
`-- data/                     bot state with addresses (git-ignored)
```

## Scope limits

- Arrivals at one airport per trip, picked up by car. No departures, no public transport.
- The waiting time (bags and passport control) is a fixed estimate, not live baggage data.
- The chat bot only knows today's flights, in German time.
- One AI step only. The AI never calculates times.
- The bot runs on your own computer while `python -m src.bot` is running. It is not hosted online.
- No user accounts, no database, no web page.

## Licence

This repository is public but has no licence, so all rights stay with the author.
