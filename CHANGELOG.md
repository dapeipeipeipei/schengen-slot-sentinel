# Changelog

All notable changes to this project will be documented in this file.

The format is loosely based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
on a best-effort basis.

## [Unreleased]

## [v0.1.0] — initial release

- Passive monitor (`monitor.py`) for diplo.de Schengen short-stay slots.
- Auto-booker (`book.py`) — single attempt then exits.
- 2Captcha integration for the image CAPTCHA.
- Telegram DM notifications on state change.
- SQLite event log (`events.db`).
- Auto-refreshing local HTML dashboard (`_dashboard.py`).
- Windows launchers: `run.bat`, `book.bat`.
- `config.toml` overrides for consulate / poll cadence / months.
