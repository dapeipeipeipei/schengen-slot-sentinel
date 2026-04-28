# Security Policy

## Reporting a vulnerability

This is a personal-use scraper, not a hosted product. If you find a security issue, please open a **private** security advisory via GitHub:

  https://github.com/dapeipeipeipei/schengen-slot-sentinel/security/advisories/new

Please **do not** include real bot tokens, real 2Captcha keys, real passport numbers, or other personal data in your report. Redact and describe the class of vulnerability instead.

## Threat model

The tool stores secrets in two files:

- `.env` — Telegram bot token, 2Captcha API key
- `personal.json` — applicant identity used by the auto-booker

Both files are listed in `.gitignore` and must **never** be committed. If you accidentally commit them, rotate the tokens / treat the data as compromised.

The local Flask control panel binds to `127.0.0.1:8080` only and has **no authentication**. Do not expose it publicly (no port forwarding, no reverse proxy without auth).

The auto-booker (`book.py`) submits a single booking attempt per run and exits — by design, to avoid suspicious repeated activity that could lead to the booking being voided.

## What's out of scope

- The tool depends on `service2.diplo.de`'s page structure. When diplo.de changes the HTML, detection may regress. That's not a vulnerability — open an issue.
- 2Captcha and Telegram Bot API are third-party services; their security posture is their own.
