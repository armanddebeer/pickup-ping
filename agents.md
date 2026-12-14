# agents.md: Pick Up Ping

Instructions for any coding agent working on this repository. Read this file and `contracts.md` before changing anything.

## Project purpose
Pick Up Ping turns live flight status into a "leave home now" pickup alert in Telegram, so the driver neither waits at arrivals nor arrives late.
Flow: flight status API -> input validation -> Python time maths -> one LLM step -> output validation -> Telegram Bot API.

## Active scope
- One input system: a flight status API (AviationStack or AeroDataBox), plus saved sample responses in `examples/`.
- One helper API: Google Routes API for drive time, with the user's typed drive time as fallback.
- One LLM transformation: pick a category and write a short message (see contract 2).
- One destination: Telegram Bot API `sendMessage`.
- Python 3.9. Do not use syntax newer than 3.9 (for example `str | None`; use `Optional[str]`).

## System contracts
All contracts live in `contracts.md` and are the source of truth:
1. Input contract: flight data in.
2. LLM contract: what the AI receives, returns and must never invent.
3. Output contract: Telegram payload, duplicates, retries and evidence.
Code must follow these contracts exactly. If code and contract disagree, stop and ask; do not quietly change either.

## Deterministic code vs LLM
- Python does: IDs, validation, all dates, times and maths, routing, retries, duplicate checks.
- The LLM does: only choosing the category and writing the message text.
- Never let the LLM calculate, choose or change a time.

## Repository map
```
pickup-ping/
├── README.md              purpose, setup, run instructions, file map
├── agents.md              this file
├── contracts.md           input, LLM and output contracts
├── src/
│   ├── input_validation.py   contract 1 (Pydantic models + checks)
│   ├── flight_client.py      calls the flight API, maps it to the input record
│   ├── routes_client.py      calls Google Routes API, fallback to typed minutes
│   ├── pickup_math.py        leave-home time calculation
│   ├── llm_transform.py      builds the prompt, calls the LLM
│   ├── output_validation.py  contract 2 + contract 3 checks
│   ├── telegram_client.py    sends to Telegram with retries
│   └── integration.py        runs the whole pipeline
├── examples/              valid/invalid inputs, LLM response, output record
├── evidence/              sent_log.jsonl and run logs (success and failure)
├── tests/                 pytest tests for every failure case
├── requirements.txt
└── .env.example           variable names only, no values
```

## Commands to run and test
```
source .venv/bin/activate
pip install -r requirements.txt
python -m src.integration --input examples/input_valid.json
python -m src.integration --input examples/input_valid.json --dry-run
python -m pytest -v
```
`--dry-run` runs everything but does not call Telegram (safe mock).

## Definition of done
- The happy path runs end to end and a message arrives in Telegram.
- Invalid data never reaches the LLM or Telegram.
- These failure cases are handled and tested: missing required field, invalid input type, LLM response not valid JSON, LLM response missing a field, destination API failure, duplicate source record.
- `examples/` holds a valid input, an invalid input, an LLM response and an output record.
- `evidence/` holds proof of at least one success and two failures.
- README explains setup and running so another student can reproduce it.

## Rules for secrets
- All keys live in `.env`, which is git-ignored. Never commit it.
- Variable names: `FLIGHT_API_KEY`, `GOOGLE_MAPS_API_KEY`, `OPENAI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
- `.env.example` lists the names with empty values.
- Never print, log, hard-code or paste a key or token, including in error messages and evidence files.

## Rules for changing files
- Change only the files needed for the current task, and say which files changed.
- Do not rename or delete files in the repository map without asking.
- Do not change `contracts.md` or this file unless asked.
- Every new behaviour needs a test in `tests/`.
- Keep functions small, typed and with clear error messages.

## Out of scope
- No agents, no MCP, no RAG, no multi-tenant product, no user accounts.
- No web frontend or database.
- No extra systems before the required path works.
- No second flight API until the core is finished (planned upgrade).
- Do not design an agent-based product.