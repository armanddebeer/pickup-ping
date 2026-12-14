# Pick Up Ping: System Contracts

## 1. Input contract (flight data in)

**Source system:** Flight status API (AviationStack or AeroDataBox), HTTPS GET, JSON response.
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
  "home_address": "Kaiserstrasse 1, 60311 Frankfurt am Main",
  "drive_minutes_fallback": 35
}
```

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
| `arrival_airport` | string | `FRA` |
| `terminal` | string or null | `1` |
| `scheduled_arrival_local` | string `HH:MM` | `15:05` |
| `expected_arrival_local` | string `HH:MM` or null | `15:40` |
| `minutes_late` | integer | `35` (negative = early) |
| `drive_minutes` | integer | `35` |
| `drive_source` | string | `live_traffic` or `user_fallback` |
| `leave_home_at` | string `HH:MM` or null | `15:45` |

All times and numbers are calculated by Python before the AI is called
(landing time + 40 min for bags - drive time = `leave_home_at`).

### Required output format (JSON only, nothing else)
| Field | Type | Rule |
|---|---|---|
| `category` | string | One of: `on_time`, `early`, `delayed`, `landed_walking_out_soon`, `cancelled` |
| `message` | string | 1 to 300 characters, plain text |

### Example valid AI response
```json
{
  "category": "delayed",
  "message": "LH400 is running 35 min late. Leave home at 15:45. Lands 15:40 at FRA T1."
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
- No `expected_arrival_local`: use `scheduled_arrival_local` and say it is based on the schedule.
- `status` is `cancelled`: category `cancelled`, tell the driver not to leave, no times.
- Not enough data to write a safe message: Python skips the AI and sends this fixed text:
  `"Pick Up Ping: no reliable update for {flight_number} yet. I'll check again soon."`

### Validation of the AI response (Python, before anything is sent)
1. Must be valid JSON. Error: `llm_invalid_json`
2. `category` and `message` must both be there. Error: `llm_missing_field: <name>`
3. `category` must be in the allowed list. Error: `llm_invalid_category`
4. `category` must match the facts: `cancelled` status must give `cancelled`, `landed` must give `landed_walking_out_soon`. Error: `llm_category_mismatch`
5. Every `HH:MM` time in `message` must appear in the context. Error: `llm_invented_time`

**On any failure:** retry the AI call once. If it fails again, Python builds a safe message from a fixed template instead:
`"Flight {flight_number}: leave home at {leave_home_at}. Expected landing {expected_arrival_local}."`

## 3. Output contract (Telegram out)

**Destination system:** Telegram Bot API
**Request method:** HTTPS `POST https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/sendMessage` with a JSON body.
**Authentication:** the bot token comes from the `TELEGRAM_BOT_TOKEN` environment variable. It is never printed, logged or committed.

### Required payload fields (sent to Telegram)
| Field | Type | Rule |
|---|---|---|
| `chat_id` | integer | From the `TELEGRAM_CHAT_ID` environment variable |
| `text` | string | 1 to 300 characters. Only text that passed contract 2 (or the fixed fallback text) |

### Example valid payload
```json
{
  "chat_id": 123456789,
  "text": "LH400 is running 35 min late. Leave home at 15:45. Lands 15:40 at FRA T1."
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