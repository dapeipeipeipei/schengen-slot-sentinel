"""Run probe() exactly once and report the result. Uses one 2Captcha credit."""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import monitor


async def main() -> int:
    print(f"[{datetime.now():%F %T}] starting one-shot probe", flush=True)
    available, shot, body, hit_month = await monitor.probe()
    print(f"[{datetime.now():%F %T}] result available={available} hit_month={hit_month}", flush=True)
    print(f"screenshot: {shot}", flush=True)
    print(f"body[0:500]:\n{body[:500]}", flush=True)

    label = "UNCERTAIN" if available is None else ("AVAILABLE" if available else "EMPTY")
    caption = f"TEST probe: {label} hit_month={hit_month} at {datetime.now():%F %T}\n\n{body[:600]}"

    try:
        await monitor.telegram_send(caption, shot)
    finally:
        try:
            Path(shot).unlink(missing_ok=True)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
