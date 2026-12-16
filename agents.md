# agents.md: Pick Up Ping

Instructions for any coding agent working on this repository. Read this file and `contracts.md` before changing anything.

## Project purpose
Pick Up Ping turns live flight status into a "leave home now" pickup alert in Telegram, so the driver neither waits at arrivals nor arrives late.
Flow: flight status API -> input validation -> Python time maths -> one LLM step -> output validation -> Telegram Bot API.

There are two ways in:
- **Pipeline** (`src/integration.py`): one run for one flight record or trip, from the terminal.
- **Telegram chat bot** (`src/bot.py`): people chat with the bot. It asks for the flight number and the address, replies with the leave time, and checks the flight again later.

Bot flow: user sends flight number -> bot asks for the address (or "same") -> AeroDataBox lookup for today -> input validation -> drive time -> Python time maths -> AI message (checked) -> reply in the same chat -> up to two later checks (about 60 min before landing, about 20 min before the leave time), with an update only if the leave time changed.

## Active scope
- One input system: the AeroDataBox flight status API (via RapidAPI), plus saved sample responses in `examples/`.
- One helper API: Google Routes API for drive time, with the user's typed drive time as fallback.
- One LLM transformation: pick a category and write a short message (see contract 2).
- One destination: Telegram Bot API `sendMessage`. The chat bot also reads messages with `getUpdates` (long polling).
- Python 3.9. Do not use syntax newer than 3.9 (for example `str | None`; use `Optional[str]`).

## System contracts
All contracts live in `contracts.md` and are the source of truth:
1. Input contract: flight data in.
2. LLM contract: what the AI receives, returns and must never invent.
3. Output contract: Telegram payload, duplicates, retries and evidence.
4. Trust boundaries: what is trusted and what is checked at each step.
Code must follow these contracts exactly. If code and contract disagree, stop and ask; do not quietly change either.

## Pickup time rule
Leave home = landing time + waiting time - drive time.
- Waiting time is 40 minutes for bags.
- If the flight comes from outside Schengen, add `PASSPORT_MINUTES` = 20, so 60 minutes.
- Inside Schengen: 40 minutes. Departure country unknown: 40 minutes, marked "unknown".

## Deterministic code vs LLM
- Python does: IDs, validation, all dates, times and maths, routing, retries, duplicate checks.
- The LLM does: only choosing the category and writing the message text.
- Never let the LLM calculate, choose or change a time.

## Repository map
```
pickup-ping/
├── README.md              purpose, setup, run instructions, file map
├── agents.md              this file
├── contracts.md           input, LLM and output contracts, trust boundaries
├── src/
│   ├── input_validation.py   contract 1 (Pydantic models + checks)
│   ├── flight_client.py      calls AeroDataBox (or a saved sample), maps it to the input record
│   ├── routes_client.py      calls Google Routes API, fallback to typed minutes
│   ├── pickup_math.py        leave-home time calculation and the Schengen passport rule
│   ├── llm_transform.py      builds the prompt, calls the LLM, retry and fallback message
│   ├── output_validation.py  contract 2 + contract 3 checks
│   ├── telegram_client.py    sends to Telegram with retries
│   ├── integration.py        runs the whole pipeline, writes evidence/sent_log.jsonl and evidence/run_log.jsonl
│   └── bot.py                Telegram chat bot (long polling), saves pickups in data/pickups.json
├── examples/              valid/invalid inputs, trip, flight samples, LLM response, output record
├── evidence/              sent_log.jsonl (successful sends) and run_log.jsonl (every run, including failures)
├── tests/                 pytest tests for every failure case, the bot and the run log
├── data/                  bot state, holds addresses, git-ignored (not in the repo)
├── requirements.txt
└── .env.example           variable names only, no values
```

## Commands to run and test
```
source .venv/bin/activate
pip install -r requirements.txt
python -m src.integration --input examples/input_valid.json --dry-run
python -m src.integration --trip examples/trip.json --sample examples/flights/delayed.json --dry-run
python -m src.integration --input examples/input_invalid.json --dry-run
python -m src.bot
python -m pytest -q
```
`--dry-run` runs everything but does not call Telegram (safe mock). `--sample` uses a saved flight response, so no AeroDataBox quota is used.
`python -m src.bot` keeps running and answers Telegram messages until Ctrl+C.

### Bot commands and messages
- `/start`: greeting, asks for the flight number.
- `/cancel`: forgets the pickup being set up or tracked.
- A flight number, e.g. `LH1113` or `lh 1113`: starts a pickup, or switches to that flight.
- An address, or `same` to reuse the last address.
- A number of minutes, only if the drive time could not be worked out.
- At most three flight lookups per pickup: when the address is sent, about 60 minutes before landing, and about 20 minutes before the leave time.

## Definition of done
- The happy path runs end to end and a message arrives in Telegram.
- Invalid data never reaches the LLM or Telegram.
- These failure cases are handled and tested: missing required field, invalid input type, LLM response not valid JSON, LLM response missing a field, destination API failure, duplicate source record.
- `examples/` holds a valid input, an invalid input, an LLM response and an output record.
- `evidence/` holds proof of at least one success and two failures.
- README explains setup and running so another student can reproduce it.

Current state (16 Dec 2026): all points above are met. `evidence/sent_log.jsonl` has the successful sends, and `evidence/run_log.jsonl` has the failed and handled-failure runs (rejected input, duplicate, AI fallback, Telegram failure).

## Rules for secrets
- All keys live in `.env`, which is git-ignored. Never commit it.
- Variable names: `FLIGHT_API_KEY`, `GOOGLE_MAPS_API_KEY`, `OPENAI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
- `.env.example` lists the names with empty values.
- Never print, log, hard-code or paste a key or token, including in error messages and evidence files.
- `data/` holds home addresses and is git-ignored. Never commit it.

## Rules for changing files
- Change only the files needed for the current task, and say which files changed.
- Do not rename or delete files in the repository map without asking.
- Do not change `contracts.md` or this file unless asked.
- Every new behaviour needs a test in `tests/`.
- Keep functions small, typed and with clear error messages.

## Clarifications found during implementation
- The flight API is AeroDataBox. AviationStack is not used.
- The wait after landing is not always 40 minutes: flights from outside Schengen get 20 extra minutes for passport control (see `origin_country`).
- The AI answer has more checks than first planned: `llm_message_too_long`, `llm_invented_number` and `llm_missing_passport`, plus `llm_unavailable` when the AI cannot be reached.
- The fallback is no longer one fixed sentence: Python writes a friendly message from the same facts, and a short "cancelled" message for cancelled flights.
- `drive_source` is `routes_api` or `user_fallback`.
- Failures used to be printed only. Every pipeline run is now also written to `evidence/run_log.jsonl`, so failed runs leave proof. A failed send is still never written to `sent_log.jsonl`.
- The chat bot writes its own short conversation and update messages in Python. They are not written by the AI, but they still pass the contract 3 payload check.
- The duplicate check is only in the pipeline. The bot avoids repeats by messaging again only when the leave time changed.

## Out of scope
- No agents, no MCP, no RAG, no multi-tenant product, no user accounts.
- No web frontend or database.
- No extra systems before the required path works.
- No second flight API until the core is finished (planned upgrade).
- Do not design an agent-based product.
