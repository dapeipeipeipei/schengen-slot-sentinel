# Schengen Slot Sentinel

**Watches the German foreign office (`service2.diplo.de`) for short-stay
Schengen visa appointment slots, solves the captcha, DMs you on Telegram
the instant something opens — and, optionally, books it for you before
the slot evaporates.**

![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)
![python: 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)
![status: personal-use](https://img.shields.io/badge/status-personal--use-orange.svg)

---

## Why this exists

I got rejected by the Austrian consulate ten days before a flight I'd
already paid for. The German consulate in Toronto was the only realistic
fallback — and on `service2.diplo.de`, Schengen short-stay slots open in
batches and disappear in under thirty seconds. There's no waitlist, no
RSS feed, no API, no email notification. You refresh the page, you solve
a captcha, you hope. By the time you've scrolled to a date, it's gone.

I wrote this so I could stop refreshing the tab. It polls in the
background, hands the captcha to 2Captcha, parses the calendar, and pings
my phone the moment it sees an open slot — fast enough that I have a
realistic shot at clicking the booking button before the next person.

It worked. I got the visa. I'm sharing the code in case it helps someone
else in the same crunch.

---

## Screenshots

![dashboard](docs/screenshot-dashboard.png)

![telegram notification](docs/screenshot-telegram.png)

![captcha solve cycle](docs/screenshot-cycle.png)

*(Screenshots not committed — drop your own under `docs/` if you want
them rendered on GitHub.)*

---

## Important disclaimers

Read this section. The author has accepted these risks; you need to
decide whether you accept them too.

- **Terms of service.** Automating interaction with `service2.diplo.de`
  is not blessed by the German Federal Foreign Office. Their ToS does
  not explicitly forbid it for personal use, but it doesn't bless it
  either. You are operating in a gray area.
- **Legality.** No laws are being broken to my knowledge. CAPTCHA-solving
  services (2Captcha, etc.) are commercial tools used widely for
  accessibility and testing. Polling a public booking page is not
  hacking. But this has not been tested in court.
- **Single-applicant, personal use only.** This tool is for one person
  trying to book one appointment for themselves. Do not point it at a
  consulate at scale. Do not run it as a service for paying customers.
  Do not use it to scalp slots and resell them on Telegram channels.
  That is exactly the abuse pattern that gets these systems hardened
  against everyone, including legitimate single users like the next
  person in your shoes.
- **Rate sanity.** The defaults (`poll_seconds = 300`, 5-minute cadence)
  are conservative on purpose. Don't crank them down. The bottleneck is
  human reaction time once the Telegram DM hits, not poll frequency.
- **No warranty.** This is shared as-is. It worked for the author on a
  specific date for a specific consulate. The diplo.de DOM changes
  without notice and the captcha implementation could swap tomorrow.
  When that happens, the script will break, and patches are welcome but
  not guaranteed.
- **Your data, your problem.** You are providing your real passport
  number, name, and DOB to a script that auto-fills a government form.
  Read `book.py` end to end before trusting it with anything important.

If you're not comfortable with any of the above, use `monitor.py` only
(passive notifications, no auto-fill) and book manually when the DM
fires.

---

## Quickstart (Windows)

1. **Install Python 3.11 or newer** from
   [python.org](https://www.python.org/downloads/). Tick the
   "Add Python to PATH" box during setup.
2. **Clone this repo** (or download the ZIP and extract):
   ```
   git clone https://github.com/[your-fork]/schengen-slot-sentinel.git
   cd schengen-slot-sentinel
   ```
3. **Copy the example configs** into real ones:
   ```
   copy config.toml.example config.toml
   copy personal.json.example personal.json
   ```
   Then create a `.env` file in the same directory with three lines:
   ```
   TELEGRAM_BOT_TOKEN=...
   TELEGRAM_CHAT_ID=...
   TWOCAPTCHA_API_KEY=...
   ```
4. **Fill in tokens.** See [CONFIG.md](CONFIG.md) for how to get a
   Telegram bot token, your Telegram chat ID, and a 2Captcha API key.
   Edit `config.toml` to match your consulate's URL parameters.
5. **Double-click `run.bat`.** It auto-creates a virtualenv, installs
   dependencies, downloads the Playwright Chromium binary on first run,
   and starts polling. Leave it running. Open `dashboard.html` in your
   browser to watch progress live.

To enable auto-booking instead of just notifications, edit `personal.json`
with your real applicant data, then double-click `book.bat`.

---

## Configuration

Full reference is in [CONFIG.md](CONFIG.md). Quick version:

`config.toml` (copy from `config.toml.example`) has four sections:

```toml
[consulate]
location_code = "toro"     # URL param from diplo.de
realm_id      = 146        # URL param
category_id   = 1056       # URL param
label         = "Toronto German Consulate Schengen short stay"

[poll]
months_to_check = ["29.04.2026", "29.05.2026"]
poll_seconds    = 300
jitter_seconds  = 60
captcha_retries = 3

[telegram]
# usually empty — keys live in .env

[twocaptcha]
# usually empty — key lives in .env
```

### Finding your consulate's URL parameters

1. Go to `https://service2.diplo.de/rktermin/extern/`.
2. Click through to your consulate, then to the appointment type
   ("Schengen-Visum, Kurzaufenthalt").
3. Look at the URL when the calendar loads. It contains
   `locationCode=`, `realmId=`, `categoryId=` — copy those.

A few `location_code` values seen in the wild (**verify your own — these
slugs are undocumented and may change**):

| Slug   | Consulate                 |
| ------ | ------------------------- |
| `toro` | Toronto, Canada           |
| `mont` | Montreal, Canada          |
| `newy` | New York, USA             |
| `lond` | London, UK                |
| `brue` | Brussels, Belgium         |
| `pari` | Paris, France             |

`realm_id` and `category_id` differ per consulate even when the slug
looks similar — always re-derive them from the URL.

---

## Modes

Two scripts, two behaviors:

### `monitor.py` — passive watcher

Polls forever. On detecting an available slot, it Telegram-DMs you and
keeps polling. **Does not click anything.** This is the safe mode — you
react to the DM and book manually in your browser. Recommended for first
use, and recommended in general unless you genuinely need the speed of
auto-booking.

Run via `run.bat` or `python monitor.py`.

### `book.py` — single-shot auto-booker

Same monitoring loop as `monitor.py`, but on detecting a slot it tries
to fill the form and submit. **One attempt then exits** — by design.
After it submits, it Telegram-DMs you the result so you can confirm in
your inbox. If it fails (form change, captcha fail mid-book, slot taken
by someone faster), the process exits and you re-launch.

Run via `book.bat` or `python book.py`. Requires a real `personal.json`.

---

## Architecture

```
            +--------------------------------+
            |   diplo.de calendar HTML       |
            |  (queue page → captcha page    |
            |   → calendar page)             |
            +-------------+------------------+
                          |
                          | Playwright (headless Chromium)
                          v
+---------+        +------+-------+        +------------+
| 2Captcha| <----->| monitor.py / | <----->| events.db  |
|  HTTP   |  png   |   book.py    |  rows  | (SQLite)   |
+---------+        +------+-------+        +-----+------+
                          |                      |
                          | bot API              | reads
                          v                      v
                  +-------+------+        +------+-------+
                  | Telegram DM  |        | _dashboard.py|
                  +--------------+        | → dashboard. |
                                          |   html       |
                                          +--------------+
```

`monitor.py` and `book.py` share the same scraping core. The captcha is
a base64 image embedded as a CSS `background:url(data:image/...)` —
extracted, posted to 2Captcha, the answer typed back into the form.
`_dashboard.py` reads `events.db` and re-renders `dashboard.html` every
cycle; the page auto-refreshes itself with a meta tag.

---

## Cost

Realistic numbers for the default 5-minute poll cadence:

- ~288 captchas / day at 2Captcha's normal rate (~$0.0005 each).
- ≈ **$0.14 / day in the boring case**, up to **$0.36 / day** including
  retries on bad solves.
- A $5 prepaid 2Captcha balance lasts roughly **two weeks** in
  continuous operation.

Cranking poll cadence below 5 minutes scales cost linearly without
meaningfully improving your odds — the rate-limiting factor is how fast
you tap the Telegram DM, not how recently the script polled.

---

## Roadmap

A wishlist, not a commitment. PRs welcome on any of these.

- Cloud / VPS deployment recipe (systemd unit, Docker image) so the tool
  doesn't depend on a Windows laptop being awake.
- Multi-consulate config — one process watching `[toro, mont, newy]` in
  parallel and DMing whichever opens first.
- Browser-extension companion that handles the *clicking* side of
  booking from your real authenticated browser session, while this tool
  just does detection.
- Pluggable captcha solver (CapSolver / AntiCaptcha / local model) so
  users aren't pinned to 2Captcha.
- Discord / Signal / email notifier alternatives to Telegram.
- Per-consulate DOM adapters — abstract away the diplo.de specifics so
  the same skeleton can watch other governments' booking pages.

---

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the short version. The
short-short version:

- One change per PR.
- Don't add this to a slot-reselling business.
- Don't commit your `.env` or `personal.json`.

Issues with reproduction steps and console output are extremely welcome.
"It doesn't work" without a log is not.

---

## License

[MIT](LICENSE). Copyright 2026.

This is a personal-use scraper, not a polished product. It is shared in
the spirit of "here's what worked for me, maybe it helps you" — not
"here's a service you should rely on for your visa."

---

## Acknowledgements

- [Playwright](https://playwright.dev/python/) — the headless browser
  that does the hard work of looking like a real Chrome session.
- [2Captcha](https://2captcha.com/) — for the captcha-solving API. Yes,
  it's mostly humans on the other end. Tip them by not abusing the
  service.
- [Telegram Bot API](https://core.telegram.org/bots/api) — for being the
  one chat platform whose bot story is genuinely simple.
- The German Federal Foreign Office, for running a public booking system
  at all. The frustration in this README is directed at the queue, not
  at them.
