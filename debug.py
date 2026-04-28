"""One-shot diagnostic: load the page like monitor.py does, then send the
current screenshot + body preview to Telegram so we can see what the bot sees.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime
from pathlib import Path

import httpx
from playwright.async_api import async_playwright


URL = (
    "https://service2.diplo.de/rktermin/extern/appointment_showMonth.do"
    "?locationCode=toro&realmId=146&categoryId=1056&dateStr=29.05.2026"
)
HERE = Path(__file__).resolve().parent
DEBUG_DIR = HERE / "debug"
DEBUG_DIR.mkdir(exist_ok=True)


def load_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip("'\"")
    return out


ENV = load_env(HERE / ".env")
BOT_TOKEN = ENV["TELEGRAM_BOT_TOKEN"]
CHAT_ID = ENV["TELEGRAM_CHAT_ID"]


async def telegram_photo(text: str, photo: Path) -> None:
    async with httpx.AsyncClient(timeout=60) as c:
        with photo.open("rb") as f:
            r = await c.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto",
                data={"chat_id": CHAT_ID, "caption": text[:1024]},
                files={"photo": (photo.name, f, "image/png")},
            )
            r.raise_for_status()


async def main() -> None:
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        ctx = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0.0.0 Safari/537.36"
            ),
            locale="en-CA",
            viewport={"width": 1280, "height": 1600},
        )
        await ctx.add_init_script(
            "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
        )
        page = await ctx.new_page()
        await page.goto(URL, wait_until="domcontentloaded", timeout=90_000)
        await asyncio.sleep(15)
        body = await page.inner_text("body")
        title = await page.title()
        slots = await page.query_selector_all('a[href*="appointment_showForm"]')
        cal = await page.query_selector("table.month")
        captcha_input = await page.query_selector(
            'input[name*="captcha" i], input[name*="Captcha"]'
        )
        captcha_img = await page.query_selector('img[src*="captcha" i]')
        shot = DEBUG_DIR / f"debug_{datetime.now():%Y%m%d_%H%M%S}.png"
        await page.screenshot(path=str(shot), full_page=True)
        await browser.close()

        caption = (
            f"DEBUG probe @ {datetime.now():%F %T}\n"
            f"title={title!r}\n"
            f"slot_links={len(slots)}\n"
            f"calendar_table={'yes' if cal else 'no'}\n"
            f"captcha_input={'yes' if captcha_input else 'no'}\n"
            f"captcha_img={'yes' if captcha_img else 'no'}\n"
            f"---body[0:500]---\n{body[:500]}"
        )
        await telegram_photo(caption, shot)
        print("debug DM sent. screenshot:", shot)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()) or 0)
