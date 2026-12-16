# Pick Up Ping: System Contracts

## 1. Input contract (flight data in)

**Source system:** AeroDataBox flight status API (via RapidAPI), HTTPS GET, JSON response.
For the demo and tests we also use saved sample responses in `examples/`.
Python turns the raw API response into the record below before anything else happens.

### Required fields
| Field | Type | Rule |
|---|---|---|
| `request_id` | string | Unique ID of this pickup request, e.g. `req-0001` |
| `flight_number` | string | Airline code + number, e.g. `LH400` (pattern `^[A-Z0-9]{2}[0-9]{1,4}$`) |
| `flight_date` | string | `YYYY-MM-DD` |
| `status` | string | One of: `scheduled`, `active`, `delayed`, `landed`, `cancelled` |
| `scheduled_arrival` | string | ISO 8601 date-time **with timezone** |
| `arrival_airport` | string | 3-letter IATA code, e.g. `FRA` |
| `home_address` | string | Not empty. Where the driver leaves from |

### Optional fields
| Field | Type | Rule |
|---|---|---|
| `estimated_arrival` | string or null | ISO 8601 with timezone |
| `actual_arrival` | string or null | ISO 8601 with timezone. Required when `status` is `landed` |
| `terminal` | string or null | e.g. `1` |
| `drive_minutes_fallback` | integer or null | 1 to 300. Used if the Google Routes API fails |
| `origin_country` | string or null | 2-letter country code of the departure airport, e.g. `ES`. Decides the passport control time |
| `origin_city` | string or null | City of the departure airport, e.g. `Madrid`. Used in the message text |

### Example valid input
```json
{
  "request_id": "req-0001",
  "flight_number": "LH400",
  "flight_date": "2026-12-14",
  "status": "delayed",
  "scheduled_arrival": "2026-12-14T15:05:00+01:00",
  "estimated_arrival": "2026-12-14T15:40:00+01:00",
  "actual_arrival": null,
  "arrival_airport": "FRA",
  "terminal": "1",
  "origin_country": "US",
  "origin_city": "New York",
  "home_address": "Kaiserstrasse 1, 60311 Frankfurt am Main",
  "drive_minutes_fallback": 35
}
```
`origin_country` and `origin_city` are optional, so the original example without them is still valid. `examples/input_valid.json` is that version.

### Example invalid input
```json
{
  "request_id": "req-0002",
  "flight_number": "LH400",
  "status": "boarding",
  "scheduled_arrival": "15:05",
  "arrival_airport": "FRA",
  "home_address": "Kaiserstrasse 1, 60311 Frankfurt am Main",
  "drive_minutes_fallback": "about half an hour"
}
```
Rejected because: `flight_date` is missing, `boarding` is not an allowed status, `15:05` has no date or timezone, and `drive_minutes_fallback` is text instead of a whole number.

### Rejection rules
The record is rejected **before** the AI or Telegram ever sees it, with a clear error:
1. A required field is missing: `missing_field: <name>`
2. A field has the wrong type: `invalid_type: <name>`
3. A value breaks its rule (pattern, allowed list, range, timestamp without timezone): `invalid_value: <name>`
4. `status` is `landed` but `actual_arrival` is empty: `invalid_value: actual_arrival`

### Traceability
`request_id` and `flight_number` travel with the record through every step and are written into the logs and the final Telegram record, so every alert can be traced back to its source data.

## 2. LLM contract (the AI step)

**Task:** One transformation only. Pick a category for the pickup situation and write one short, friendly Telegram message.
The AI does **no** maths, makes no decisions about times, and never sees secrets or the home address.

### Context the AI receives (prepared by Python)
| Field | Type | Example |
|---|---|---|
| `flight_number` | string | `LH400` |
| `status` | string | `delayed` |
| `origin_city` | string or null | `Madrid` |
| `arrival_airport` | string | `FRA` |
| `terminal` | string or null | `1` |
| `scheduled_arrival_local` | string `HH:MM` | `15:05` |
| `expected_arrival_local` | string `HH:MM` or null | `15:40` |
| `minutes_late` | integer | `35` (negative = early) |
| `drive_minutes` | integer | `35` |
| `drive_source` | string | `routes_api` or `user_fallback` |
| `passport_control` | boolean or string | `true` = from outside Schengen, `false` = inside Schengen, `"unknown"` = no departure country |
| `bag_minutes` | integer | `40` |
| `passport_minutes` | integer | `20` if `passport_control` is `true`, else `0` |
| `wait_minutes` | integer | `40` or `60`: minutes from landing until the passenger walks out |
| `will_update` | boolean | `true` unless the flight has landed or is cancelled |
| `leave_home_at` | string `HH:MM` or null | `15:45` (null if cancelled) |

All times and numbers are calculated by Python before the AI is called:

`leave_home_at` = landing time + waiting time - drive time.

### Waiting time and the passport rule
| Departure country (`origin_country`) | `passport_control` | Waiting time |
|---|---|---|
| Inside Schengen, e.g. `ES`, `DE` | `false` | 40 min (bags) |
| Outside Schengen, e.g. `US`, `GB`, `AE` | `true` | 40 min (bags) + `PASSPORT_MINUTES` = 20 min, so 60 min |
| Missing or unknown | `"unknown"` | 40 min (bags), and the flight is marked "unknown" |

The AI mentions passport control only when `passport_control` is `true`.

### Required output format (JSON only, nothing else)
| Field | Type | Rule |
|---|---|---|
| `category` | string | One of: `on_time`, `early`, `delayed`, `landed_walking_out_soon`, `cancelled` |
| `message` | string | 1 to 300 characters, plain text |

### Example valid AI response
A real answer from the AI for LH401 from Madrid (saved in `examples/llm_response.json`):
```json
{
  "category": "delayed",
  "message": "LH401 from Madrid is running about 35 minutes late. It should land at 15:40. Bags usually take around 40 minutes, and the drive is about 35 minutes. 🚗 Leave home at 15:45. I'll message you again if anything changes."
}
```

### Example rejected AI response
```json
{
  "category": "running_late",
  "message": "Your flight is late because of bad weather. Leave at 15:30, gate B44."
}
```
Rejected because: `running_late` is not an allowed category, `15:30` is a time Python never calculated, and the weather reason and gate number were invented.

### Fields the AI must not invent
- Any time or number that is not in the context (times, delays, drive minutes).
- Gate, baggage belt, terminal (if null) or reasons for a delay.
- Flight numbers or airport codes other than the ones given.

### When the source lacks information
- No estimated arrival: Python uses `scheduled_arrival_local` as the expected landing time.
- `status` is `cancelled`: category `cancelled`, tell the driver not to leave, no times.
- `origin_city` is null: leave out "from <city>".
- `terminal` is null: leave out the terminal.
- `passport_control` is `false` or `"unknown"`: say nothing about passports.

### Validation of the AI response (Python, before anything is sent)
1. Must be valid JSON. Error: `llm_invalid_json`
2. `category` and `message` must both be there. Error: `llm_missing_field: <name>`
3. `message` must be at most 300 characters. Error: `llm_message_too_long`
4. `category` must be in the allowed list. Error: `llm_invalid_category`
5. `category` must match the facts: `cancelled` status must give `cancelled`, `landed` must give `landed_walking_out_soon`. Error: `llm_category_mismatch`
6. Every `HH:MM` time in `message` must appear in the context. Error: `llm_invented_time`
7. Every "N minutes" in `message` must be a number Python gave the AI (minutes late or early, drive, bags, passport or waiting minutes). Error: `llm_invented_number`
8. If `passport_control` is `true`, `message` must mention the passport. Error: `llm_missing_passport`

**On any failure:** retry the AI call once. If the AI cannot be reached at all (no key, network down, OpenAI outage), the error is `llm_unavailable`. If the second try also fails, Python writes a safe, friendly message from the same facts, in the same style as the AI message. For a cancelled flight it is:
`"Flight {flight_number} is cancelled, so there's no need to leave."`
The result then has `"message_source": "fallback"`, and the run is logged in `evidence/run_log.jsonl` as a handled failure.

## 3. Output contract (Telegram out)

**Destination system:** Telegram Bot API
**Request method:** HTTPS `POST https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/sendMessage` with a JSON body.
**Authentication:** the bot token comes from the `TELEGRAM_BOT_TOKEN` environment variable. It is never printed, logged or committed.

### Required payload fields (sent to Telegram)
| Field | Type | Rule |
|---|---|---|
| `chat_id` | integer | Pipeline: from the `TELEGRAM_CHAT_ID` environment variable. Chat bot: the chat that wrote to the bot |
| `text` | string | 1 to 300 characters. Only text that passed contract 2 (or the fixed fallback text) |

### Example valid payload
The payload for the AI answer above (saved in `examples/output_record.json`; `chat_id` is a placeholder):
```json
{
  "chat_id": 123456789,
  "text": "LH401 from Madrid is running about 35 minutes late. It should land at 15:40. Bags usually take around 40 minutes, and the drive is about 35 minutes. 🚗 Leave home at 15:45. I'll message you again if anything changes."
}
```

### Example rejected payload
```json
{
  "chat_id": "my phone",
  "text": ""
}
```
Rejected because: `chat_id` is not a number and `text` is empty. Nothing is sent. Error: `output_invalid: <field>`

### Duplicate protection (idempotency)
- Every alert gets an `idempotency_key` = `request_id:status:leave_home_at`, e.g. `req-0001:delayed:15:45`.
- Before sending, Python checks `evidence/sent_log.jsonl`. If the key is already there, the alert is skipped with `duplicate_skipped`.
- A real change (new status or new leave time) makes a new key, so the driver still gets the update.

### Destination failure
- Timeout, HTTP 429 or 5xx: retry up to 3 times, waiting 1s, 2s, then 4s.
- HTTP 400, 401 or 403 (bad token or chat ID): no retry, stop with `destination_failed: <status code>`.
- Telegram answers `"ok": false`: treated as a failure.
- A failed send is **never** written to the sent log, so it can be retried later.
- Every failed send is written to `evidence/run_log.jsonl` with outcome `failed`.

### Chat bot updates
The chat bot sends its own short messages for the conversation (greeting, questions, errors) and for updates. Update messages are written by Python from the calculated facts, for example `"⏰ Update: LH1113 is now landing at 16:10. Leave home at 16:05 instead."`, and go through the same payload check.

### Evidence (links the output to the source)
After a successful send, one line is added to `evidence/sent_log.jsonl`:
```json
{
  "request_id": "req-0001",
  "flight_number": "LH400",
  "status": "delayed",
  "category": "delayed",
  "leave_home_at": "15:45",
  "idempotency_key": "req-0001:delayed:15:45",
  "message_source": "llm",
  "message_id": 5521,
  "sent_at": "2026-12-14T14:40:12+01:00"
}
```
`message_source` is `llm` or `fallback`, so we can always see whether the AI wrote the text.

### Run log (proof of failed and handled-failure runs)
Every pipeline run adds one line to `evidence/run_log.jsonl`, whatever the outcome:
```json
{"logged_at": "2026-12-16T10:30:46+00:00", "outcome": "duplicate_skipped", "is_failure": true, "request_id": "req-0001", "flight_number": "LH400", "error_type": "duplicate_skipped", "errors": null, "idempotency_key": "req-0001:delayed:15:45", "message_source": null, "llm_errors": [], "mode": "dry_run"}
```
| `outcome` | Meaning | `is_failure` |
|---|---|---|
| `sent` | Telegram accepted the message | false |
| `dry_run` | Everything worked, sending skipped | false |
| `rejected` | Input, flight lookup or payload broke a contract | true |
| `duplicate_skipped` | The same alert was already sent | true |
| `failed` | Telegram did not accept the message | true |
| `sent_with_fallback` / `dry_run_with_fallback` | The AI failed twice, Python wrote the message | true |

The run log stores only these fields: never the home address, the message text, keys or tokens. `logged_at` is in UTC.

## 4. Trust boundaries

A trust boundary is a place where data moves between something we control (our Python code) and something we do not fully control. At every boundary we decide what we trust and what we check.

| Boundary | What comes in or goes out | Trusted? | What we check or protect |
|---|---|---|---|
| Flight API (AeroDataBox) -> Python | Flight status, times, terminal, departure country and city | Not trusted | Turned into the contract 1 record, then checked by `input_validation.py`. Unknown status words, missing times or bad country codes are rejected or treated as unknown. A failed lookup stops with `source_failed` |
| User chat input (Telegram bot) -> Python | Flight numbers, addresses, drive minutes, commands | Not trusted | Flight numbers are cleaned and checked against the flight number pattern. Addresses must be 5 to 200 characters. Drive minutes must be a whole number from 1 to 300. The flight record built from the lookup still goes through contract 1 |
| Saved files (`examples/`, `data/pickups.json`) -> Python | Sample records and saved bot state | Samples are not trusted; bot state is ours | Samples go through contract 1 like live data. If the bot state file cannot be read, the bot starts empty instead of crashing |
| Google Routes -> Python | Drive time in seconds | Not trusted | Any error or odd answer falls back to the typed drive time. The result is at least 1 minute |
| Python -> AI (OpenAI) | Prepared facts only | Our output | The home address, keys and tokens are never sent to the AI |
| AI -> Python | JSON with `category` and `message` | Not trusted | Contract 2 checks. Retry once, then Python's safe message. The AI never decides a time |
| Python -> Telegram | Payload with `chat_id` and `text` | Our output, checked before sending | Contract 3 checks `chat_id` and text length. Only text that passed contract 2, or Python's own text, is sent. Duplicates are skipped |
| Telegram -> Python | Send result, new chat messages | Not trusted | `ok` must be true. Errors never include the bot token |
| Secrets (`.env`) | API keys, bot token, chat ID | Secret | Read from environment variables only. `.env` is git-ignored. Never printed, logged, committed or written to evidence |
| Evidence and data files | Logs and saved pickups | Ours | Evidence holds no addresses, message texts or secrets. `data/` holds addresses and is git-ignored |

In short: Python trusts its own calculations, and checks everything that comes from outside before using it or passing it on.
