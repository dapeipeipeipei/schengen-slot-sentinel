# Configuration

This document covers everything you need to wire the tool up to your own
consulate, your own Telegram bot, and your own 2Captcha account.

If you just want the short version, look at `config.toml.example` — the
inline comments cover 80% of what's here.

---

## Files at a glance

| File                    | Purpose                                | Committed? |
| ----------------------- | -------------------------------------- | ---------- |
| `config.toml`           | Consulate, poll cadence, months        | No (gitignored) |
| `config.toml.example`   | Template you copy from                 | Yes        |
| `.env`                  | Bot tokens / API keys                  | No (gitignored) |
| `personal.json`         | Real applicant data for auto-booker    | No (gitignored) |
| `personal.json.example` | Booker form template                   | Yes        |

The Python scripts read **`config.toml`**, not `config.toml.example`. Same
for `personal.json`. Copy the `.example` files, then edit the copies.

---

## `config.toml`

### `[consulate]`

```toml
[consulate]
location_code = "toro"
realm_id      = 146
category_id   = 1056
label         = "Toronto German Consulate Schengen short stay"
```

These four values pin the tool to a specific consulate and a specific
appointment type. To find yours:

1. Open https://service2.diplo.de/rktermin/extern/ in a browser.
2. Navigate manually: pick your country, your consulate, then the
   appointment type ("Schengen-Visum, Kurzaufenthalt" / Schengen short stay,
   or whatever applies to you).
3. When you land on a calendar view, look at the URL bar. It will look
   roughly like:

   ```
   https://service2.diplo.de/rktermin/extern/appointment_showMonth.do
       ?locationCode=toro&realmId=146&categoryId=1056&dateStr=29.04.2026
   ```

4. Copy `locationCode`, `realmId`, `categoryId` straight out of that URL
   into `config.toml`.

A few `location_code` values seen in the wild — **verify by checking the URL
yourself, these slugs are not officially documented and can change**:

| Slug    | Consulate (approx)         |
| ------- | -------------------------- |
| `toro`  | Toronto, Canada            |
| `mont`  | Montreal, Canada           |
| `newy`  | New York, USA              |
| `lond`  | London, UK                 |
| `brue`  | Brussels, Belgium          |
| `pari`  | Paris, France              |

`realm_id` and `category_id` differ per consulate even when the slug looks
similar — never copy-paste them across consulates without re-checking.

`label` is just for human-readable output (Telegram messages, the
dashboard). Set it to whatever helps you remember which instance is running.

### `[poll]`

```toml
[poll]
months_to_check  = ["29.04.2026", "29.05.2026"]
poll_seconds     = 300
jitter_seconds   = 60
captcha_retries  = 3
```

- **`months_to_check`** — list of `DD.MM.YYYY` strings. The day component is
  irrelevant; diplo.de returns the whole calendar month. Order **matters**
  — the script checks earliest first and stops at the first month that has
  an open slot. Put your earliest acceptable month first.
- **`poll_seconds`** — base sleep between cycles. 300 (5 min) is sane.
  Going under 120s is wasteful — captcha cost rises linearly while
  detection latency only marginally improves.
- **`jitter_seconds`** — random extra delay added per cycle, uniform on
  `[0, jitter_seconds]`. Avoids exact periodicity.
- **`captcha_retries`** — within a single cycle, how many bad-captcha
  attempts before bailing and waiting for the next cycle.

### `[telegram]`

You can put `bot_token` and `chat_id` here, but the recommended location is
`.env` — see below.

### `[twocaptcha]`

Same: `api_key` can live here, but `.env` is recommended.

---

## `.env`

Sits next to `monitor.py`. Three keys:

```
TELEGRAM_BOT_TOKEN=1234567890:AA...
TELEGRAM_CHAT_ID=1234567890
TWOCAPTCHA_API_KEY=...
```

Values in `.env` win over values in `config.toml`. `.env` is gitignored —
keep it that way.

---

## Telegram setup

You need a bot token and a chat ID.

### 1. Create a bot

1. Open Telegram, search for `@BotFather`, start a chat.
2. Send `/newbot`.
3. Pick a display name (anything) and a username (must end in `bot`, e.g.
   `myname_visa_bot`).
4. BotFather replies with an **HTTP API token** that looks like
   `1234567890:AAFWHGrbFdRQYKPDV2pR8kV3PTfmFCol6VA`. Copy it into
   `TELEGRAM_BOT_TOKEN`.

### 2. Find your chat ID

The simplest path:

1. In Telegram, search for `@userinfobot`, start a chat, send any message.
2. It replies with your numeric user ID. That's your `TELEGRAM_CHAT_ID`.

### 3. Start a chat with your own bot

This step is mandatory and easy to miss. Bots cannot DM you out of the
blue — you must initiate the conversation first.

1. Search for your bot by the username you picked in step 1.
2. Click **Start** (or send `/start`).

That's it. Run `python monitor.py` once; on the first detected slot, it'll
DM you.

---

## 2Captcha setup

1. Create an account at https://2captcha.com — pick the **Customer**
   account type (not Worker).
2. Top up your balance. $5 USD is plenty for a couple weeks of polling at
   5-minute cadence.
3. Open your dashboard, copy the API key from the top right.
4. Paste it into `.env` as `TWOCAPTCHA_API_KEY=...`.

The image CAPTCHA used by diplo.de costs roughly $0.0005 per solve at
2Captcha's normal rates, so a 5-minute poll cycle (~288 cycles/day) runs
about $0.36/day. Real cost depends on retry rate — bad solves don't get
charged, but the retries do.

---

## `personal.json` (booker only)

Only needed if you run `book.py`. Schema is in `personal.json.example`.
This is the data the booker pours into the diplo.de form fields after a
slot is detected.

Critical: dates are German format (`DD.MM.YYYY`), names should match your
passport exactly, and the email field appears twice (`email` and
`emailRepeat`) — fill in both.

If you only ever use `monitor.py` (passive notifications, no auto-book),
you can ignore `personal.json` entirely.
