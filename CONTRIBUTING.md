# Contributing

Thanks for considering a contribution. This is a small, opinionated personal
tool — keep that scale in mind. Boring patches that fix real bugs are far
more welcome than ambitious refactors.

## Ground rules

- **No scraping at scale.** This project exists to help one person, one trip
  at a time. Patches that turn it into a slot-reseller, multi-account farm,
  or commercial scalping service will be rejected. See the disclaimers in
  the [README](README.md).
- **Don't commit secrets.** `.env`, real `personal.json`, real `config.toml`,
  `events.db`, and `dashboard.html` are gitignored. Verify before pushing.
- **Don't commit binaries.** No screenshots in PRs unless they go in
  `docs/`. No `cycle_*.png` artifacts.

## Running

There is no test harness wired up to CI yet. Local quick checks:

```bash
# Smoke-test the captcha + page parsing pipeline once and exit.
python test_once.py

# Full booking flow test (uses a fake/mocked target).
python test_booking_flow.py

# Adversarial cases — bad captchas, dropped sessions, etc.
python test_booking_adversarial.py
```

If you change `monitor.py` or `book.py`, run `test_booking_flow.py` and
`test_booking_adversarial.py` before opening a PR.

## Code style

No formal linter or formatter. Match the existing style:

- 4-space indents, type hints where they help, `from __future__ import
  annotations` at the top.
- Stick to the standard library plus what's already in `requirements.txt`.
  Adding a new dependency needs a justification in the PR description.
- Keep print logging — `monitor.py` is meant to be readable in a console
  while it runs.

## Bug reports

A useful bug report includes:

> What I ran (`monitor.py` / `book.py`), what happened (paste the last ~30
> lines of console output), what I expected, and the consulate / category
> IDs from my `config.toml`. If a captcha or page parse failed, the
> screenshot in `debug/` is gold — attach it.

Open an issue on GitHub. Strip Telegram tokens, 2Captcha API keys, and your
passport number before pasting anything.

## Pull requests

- One change per PR.
- Reference the issue number if there is one.
- Brief description of *why* — the *what* is in the diff.
