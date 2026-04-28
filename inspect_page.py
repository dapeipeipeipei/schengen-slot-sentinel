"""Load the URL once, wait for it to settle, dump all imgs/inputs/forms.
Tells us what selectors to actually use.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from playwright.async_api import async_playwright


URL = (
    "https://service2.diplo.de/rktermin/extern/appointment_showMonth.do"
    "?locationCode=toro&realmId=146&categoryId=1056&dateStr=29.05.2026"
)
HERE = Path(__file__).resolve().parent
DEBUG_DIR = HERE / "debug"
DEBUG_DIR.mkdir(exist_ok=True)


async def main() -> None:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        ctx = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0.0.0 Safari/537.36"
            ),
            locale="en-CA",
        )
        page = await ctx.new_page()
        await page.goto(URL, wait_until="networkidle", timeout=180_000)
        print(f"after goto, url={page.url}")

        # Wait actively for captcha-page text
        for _ in range(30):
            txt = await page.inner_text("body")
            if "Please enter here the text" in txt or "Schengen Visa" in txt and "picture above" in txt:
                break
            await asyncio.sleep(2)

        print("==== body text ====")
        print((await page.inner_text("body"))[:1500])
        print("==== imgs ====")
        imgs = await page.evaluate(
            "[...document.querySelectorAll('img')]"
            ".map(i => ({src: i.getAttribute('src'), alt: i.alt, id: i.id, cls: i.className, w: i.width, h: i.height}))"
        )
        for i, info in enumerate(imgs):
            print(f"  [{i}] {info}")

        print("==== inputs ====")
        inputs = await page.evaluate(
            "[...document.querySelectorAll('input')]"
            ".map(i => ({name: i.name, type: i.type, id: i.id, value: i.value, maxLength: i.maxLength}))"
        )
        for i, info in enumerate(inputs):
            print(f"  [{i}] {info}")

        print("==== forms ====")
        forms = await page.evaluate(
            "[...document.querySelectorAll('form')]"
            ".map(f => ({action: f.action, method: f.method, id: f.id, name: f.name}))"
        )
        for i, info in enumerate(forms):
            print(f"  [{i}] {info}")

        html_path = DEBUG_DIR / "page_dump.html"
        html_path.write_text(await page.content(), encoding="utf-8")
        print(f"==== full HTML saved to {html_path} (len={html_path.stat().st_size}) ====")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
