"""Watch the Toronto German consulate Schengen appointment page.

Polls every ~8 min using a real headless browser. Each cycle:
  1. Load the page (passes through diplo.de's queue interstitial).
  2. If the CAPTCHA page appears, extract the base64 image embedded
     in the <captcha><div style="background:url(data:image/...)">,
     send it to 2Captcha for solving, type the answer, click Continue.
  3. On the calendar page, look for clickable appointment time-slot links.
  4. On state change (EMPTY -> AVAILABLE) DM the user via Telegram.
"""

from __future__ import annotations

import asyncio
import base64
import os
import random
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

import _dashboard

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import httpx
from playwright.async_api import Page, async_playwright
from twocaptcha import TwoCaptcha


URL_TEMPLATE = (
    "https://service2.diplo.de/rktermin/extern/appointment_showMonth.do"
    "?locationCode=toro&realmId=146&categoryId=1056&dateStr={date_str}"
)
DAY_URL_TEMPLATE = (
    "https://service2.diplo.de/rktermin/extern/appointment_showDay.do"
    "?locationCode=toro&realmId=146&categoryId=1056&dateStr={date_str}"
)
# How many months ahead (counting today's month as month 0) to scan when no
# explicit list is given. Auto-rolls forward as time passes.
HORIZON_MONTHS = 6

# If non-empty, this list overrides the auto-horizon. Power-user / testing.
EXPLICIT_MONTHS_LIST: list[str] = []

# Optional date-range filter (alerts only fire when at least one slot's date
# falls in [from, to] inclusive). None = no filter on that side.
DATE_RANGE_FROM: date | None = None
DATE_RANGE_TO: date | None = None

POLL_SECONDS = 300
JITTER_SECONDS = 60
CAPTCHA_RETRIES = 3


def get_months_to_check() -> list[str]:
    """Compute which dateStr values to navigate to this cycle.
    If EXPLICIT_MONTHS_LIST is set, use it. Otherwise generate today + N months.
    Auto-advances as days pass (recomputed each call).
    """
    if EXPLICIT_MONTHS_LIST:
        return list(EXPLICIT_MONTHS_LIST)
    today = date.today()
    out: list[str] = []
    seen: set[tuple[int, int]] = set()
    for i in range(HORIZON_MONTHS + 1):
        y = today.year
        m = today.month + i
        while m > 12:
            m -= 12
            y += 1
        key = (y, m)
        if key in seen:
            continue
        seen.add(key)
        out.append(f"01.{m:02d}.{y}")
    return out


# Backward-compat module-level alias. Kept in sync each cycle by main loop.
MONTHS_TO_CHECK: list[str] = get_months_to_check()

HERE = Path(__file__).resolve().parent
DEBUG_DIR = HERE / "debug"
DEBUG_DIR.mkdir(exist_ok=True)
STATE_FILE = HERE / ".state"
DB_FILE = HERE / "events.db"
DASHBOARD_FILE = HERE / "dashboard.html"
CONFIG_FILE = HERE / "config.toml"


def _parse_dmy(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%d.%m.%Y").date()
    except Exception:
        return None


def _load_config_overrides() -> None:
    """Override module-level constants from config.toml if present.

    Reads the [poll] table:
        # If set, used instead of horizon. Power-user override.
        months_to_check = ["29.04.2026", ...]
        # Auto-horizon: scan today + N months when months_to_check is empty.
        horizon_months = 6
        # Optional alert filter (DD.MM.YYYY, inclusive). Empty = no filter.
        date_range_from = "27.04.2026"
        date_range_to   = "31.07.2026"
        poll_seconds = 300
        jitter_seconds = 60
    """
    global EXPLICIT_MONTHS_LIST, MONTHS_TO_CHECK
    global HORIZON_MONTHS, DATE_RANGE_FROM, DATE_RANGE_TO
    global POLL_SECONDS, JITTER_SECONDS
    if not CONFIG_FILE.exists():
        return
    try:
        import tomllib
        with CONFIG_FILE.open("rb") as f:
            cfg = tomllib.load(f)
    except Exception as e:
        print(f"  config.toml load failed, using defaults: {e!r}", flush=True)
        return
    poll = cfg.get("poll", {}) if isinstance(cfg, dict) else {}
    months = poll.get("months_to_check")
    if isinstance(months, list) and all(isinstance(m, str) for m in months) and months:
        EXPLICIT_MONTHS_LIST = list(months)
    hz = poll.get("horizon_months")
    if isinstance(hz, int) and hz >= 0:
        HORIZON_MONTHS = hz
    DATE_RANGE_FROM = _parse_dmy(poll.get("date_range_from"))
    DATE_RANGE_TO = _parse_dmy(poll.get("date_range_to"))
    ps = poll.get("poll_seconds")
    if isinstance(ps, int) and ps > 0:
        POLL_SECONDS = ps
    js = poll.get("jitter_seconds")
    if isinstance(js, int) and js >= 0:
        JITTER_SECONDS = js
    MONTHS_TO_CHECK = get_months_to_check()


_load_config_overrides()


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
BOT_TOKEN = ENV.get("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = ENV.get("TELEGRAM_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID", "")
TWOCAPTCHA_KEY = ENV.get("TWOCAPTCHA_API_KEY") or os.getenv("TWOCAPTCHA_API_KEY", "")

solver = TwoCaptcha(TWOCAPTCHA_KEY) if TWOCAPTCHA_KEY else None


async def telegram_send(
    text: str, photo: Path | None = None, silent: bool = False
) -> None:
    async with httpx.AsyncClient(timeout=60) as c:
        if photo and photo.exists():
            with photo.open("rb") as f:
                r = await c.post(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto",
                    data={
                        "chat_id": CHAT_ID,
                        "caption": text[:1024],
                        "disable_notification": "true" if silent else "false",
                    },
                    files={"photo": (photo.name, f, "image/png")},
                )
        else:
            r = await c.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                json={
                    "chat_id": CHAT_ID,
                    "text": text,
                    "disable_web_page_preview": True,
                    "disable_notification": silent,
                },
            )
        r.raise_for_status()


def _solve_normal_captcha(image_path: str) -> str:
    assert solver is not None
    return solver.normal(image_path)["code"]


async def _on_captcha_page(page: Page) -> bool:
    return (await page.query_selector('input[name="captchaText"]')) is not None


async def _extract_captcha_to(page: Page, dest: Path) -> bool:
    """Pull the base64 image embedded in <captcha><div style="background:url(...)">.
    Saves to dest. Returns True on success.
    """
    data_uri = await page.evaluate(
        """() => {
            const el = document.querySelector('captcha div')
                   || document.querySelector('captcha')
                   || document.querySelector('div[style*="data:image"]');
            if (!el) return null;
            const style = el.getAttribute('style') || '';
            const m = style.match(/url\\((['"]?)(data:[^'")]+)\\1\\)/);
            return m ? m[2] : null;
        }"""
    )
    if not data_uri or "," not in data_uri:
        return False
    _header, b64 = data_uri.split(",", 1)
    try:
        dest.write_bytes(base64.b64decode(b64))
        return True
    except Exception as e:
        print(f"  base64 decode failed: {e!r}", flush=True)
        return False


async def _solve_and_submit(page: Page) -> bool:
    """If on CAPTCHA page, solve & submit. Returns True if we left it."""
    if not await _on_captcha_page(page):
        return True

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    cap_path = DEBUG_DIR / f"debug_cap_{ts}.png"
    if not await _extract_captcha_to(page, cap_path):
        el = await page.query_selector("captcha div") or await page.query_selector("captcha")
        if el:
            await el.screenshot(path=str(cap_path))
        else:
            print("  cannot locate captcha element", flush=True)
            return False

    answer = await asyncio.to_thread(_solve_normal_captcha, str(cap_path))
    print(f"  2captcha answer={answer!r}", flush=True)
    try:
        cap_path.rename(cap_path.with_name(f"debug_cap_{ts}_ans-{answer}.png"))
    except Exception:
        pass

    inp = await page.query_selector('input[name="captchaText"]')
    if not inp:
        print("  captcha input field not found", flush=True)
        return False
    await inp.fill("")
    await inp.type(answer, delay=40)

    btn = await page.query_selector(
        'input#appointment_captcha_month_appointment_showMonth, '
        'input[name="action:appointment_showMonth"][type="submit"]'
    )
    if btn:
        print("  clicking Continue", flush=True)
        await btn.click()
    else:
        print("  Continue button missing, pressing Enter", flush=True)
        await inp.press("Enter")

    try:
        await page.wait_for_load_state("networkidle", timeout=45_000)
    except Exception:
        pass
    await asyncio.sleep(2)

    if await _on_captcha_page(page):
        ps = DEBUG_DIR / f"debug_after_submit_{ts}.png"
        try:
            await page.screenshot(path=str(ps), full_page=True)
            print(f"  still on CAPTCHA after submit; saved {ps.name}", flush=True)
        except Exception:
            pass
        return False
    print("  past CAPTCHA", flush=True)
    return True


SLOT_LINK_SELECTOR = (
    'a[href*="appointment_show"]:not([href*="appointment_showMonth"]), '
    'a[href*="appointment_book"]'
)
SLOT_TEXT_HINTS = (
    "appointments are available",
    "termine sind verfügbar",
    "termine sind verfuegbar",
)


async def _has_slot_signal(page: Page) -> bool:
    if await page.query_selector(SLOT_LINK_SELECTOR):
        return True
    try:
        body = (await page.inner_text("body")).lower()
    except Exception:
        return False
    return any(h in body for h in SLOT_TEXT_HINTS)


async def _check_one_month(page: Page, date_str: str) -> tuple[bool | None, Path, str]:
    """Load one month's calendar and return (available, shot, body)."""
    url = URL_TEMPLATE.format(date_str=date_str)
    print(f"  checking month {date_str}", flush=True)
    await page.goto(url, wait_until="networkidle", timeout=180_000)

    settle_deadline = asyncio.get_event_loop().time() + 90
    while asyncio.get_event_loop().time() < settle_deadline:
        if await _on_captcha_page(page):
            print("  settled: CAPTCHA visible", flush=True)
            break
        if await _has_slot_signal(page):
            print("  settled: slot signal visible", flush=True)
            break
        if await page.query_selector("table.month"):
            print("  settled: calendar table visible", flush=True)
            break
        txt = await page.inner_text("body")
        if any(s in txt for s in (
            "keine Termine",
            "no appointments",
            "Unfortunately, there are no",
            "We are sorry",
        )):
            print("  settled: no-appointments text", flush=True)
            break
        await asyncio.sleep(2)

    for attempt in range(1, CAPTCHA_RETRIES + 1):
        if not await _on_captcha_page(page):
            break
        print(f"  captcha attempt {attempt}", flush=True)
        if await _solve_and_submit(page):
            break
    else:
        body = await page.inner_text("body")
        shot = DEBUG_DIR / f"shot_{datetime.now():%Y%m%d_%H%M%S}_{date_str}.png"
        await page.screenshot(path=str(shot), full_page=True)
        return None, shot, body[:1500]

    try:
        await page.wait_for_function(
            """() => {
                const t = (document.body && document.body.innerText) || '';
                const tlow = t.toLowerCase();
                if (document.querySelector('a[href*="appointment_show"]:not([href*="appointment_showMonth"])')) return true;
                if (document.querySelector('a[href*="appointment_book"]')) return true;
                if (tlow.includes('appointments are available')) return true;
                if (tlow.includes('termine sind verfügbar')) return true;
                if (document.querySelector('table.month')) return true;
                if (/keine Termine|no appointments|Unfortunately, there are no|We are sorry/i.test(t)) return true;
                return false;
            }""",
            timeout=60_000,
        )
    except Exception:
        pass

    slots = await page.query_selector_all(SLOT_LINK_SELECTOR)
    body = await page.inner_text("body")
    body_low = body.lower()
    shot = DEBUG_DIR / f"shot_{datetime.now():%Y%m%d_%H%M%S}_{date_str}.png"
    await page.screenshot(path=str(shot), full_page=True)

    has_slot_signal = bool(slots) or any(h in body_low for h in SLOT_TEXT_HINTS)
    if has_slot_signal:
        slot_dates = await _extract_slot_dates(page, body)
        in_range = _filter_dates_in_range(slot_dates)
        all_str = ",".join(slot_dates) if slot_dates else "(no parseable dates)"
        if in_range:
            tail = f"\n\n[slot dates] {all_str}\n[in range] {','.join(in_range)}"
            return True, shot, (body[:1400] + tail)
        # Slots exist but none within the user's filter range.
        tail = f"\n\n[slot dates seen but out of range] {all_str}"
        return False, shot, (body[:1400] + tail)

    calendar = await page.query_selector("table.month")
    no_appt_text = any(
        s in body_low
        for s in (
            "keine termine",
            "no appointments",
            "unfortunately, there are no",
            "we are sorry",
        )
    )
    if calendar or no_appt_text:
        return False, shot, body[:1500]

    html_dump = DEBUG_DIR / f"uncertain_{datetime.now():%Y%m%d_%H%M%S}_{date_str}.html"
    try:
        html_dump.write_text(await page.content(), encoding="utf-8")
        print(f"  saved uncertain HTML to {html_dump.name}", flush=True)
    except Exception:
        pass
    return None, shot, body[:1500]


_DATE_RE = re.compile(r"\b(\d{2}\.\d{2}\.\d{4})\b")


async def _extract_slot_dates(page: Page, body_text: str | None = None) -> list[str]:
    """Pull the DD.MM.YYYY date associated with each slot link on the page.
    Falls back to scanning the body text when href has no date."""
    seen: list[str] = []
    seen_set: set[str] = set()
    try:
        links = await page.query_selector_all(SLOT_LINK_SELECTOR)
    except Exception:
        links = []
    for link in links:
        try:
            href = await link.get_attribute("href") or ""
            text = (await link.inner_text()) or ""
        except Exception:
            continue
        for m in _DATE_RE.finditer(href + " " + text):
            d = m.group(1)
            if d not in seen_set:
                seen.append(d)
                seen_set.add(d)
    if not seen and body_text:
        for m in _DATE_RE.finditer(body_text):
            d = m.group(1)
            if d not in seen_set:
                seen.append(d)
                seen_set.add(d)
    return seen


def _extract_in_range_dates_from_body(body: str) -> list[str]:
    """Pull the '[in range] D1,D2,...' marker the probe put into the body tail."""
    m = re.search(r"\[in range\]\s*([0-9., ]+)", body)
    if m:
        return [s.strip() for s in m.group(1).split(",") if s.strip()]
    m = re.search(r"\[slot dates\]\s*([0-9., ]+)", body)
    if m:
        return [s.strip() for s in m.group(1).split(",") if s.strip()]
    return []


def _filter_dates_in_range(dates: list[str]) -> list[str]:
    """Keep only dates within DATE_RANGE_FROM..DATE_RANGE_TO inclusive.
    If neither bound is set, return everything."""
    if DATE_RANGE_FROM is None and DATE_RANGE_TO is None:
        return list(dates)
    out = []
    for ds in dates:
        try:
            d = datetime.strptime(ds, "%d.%m.%Y").date()
        except Exception:
            continue
        if DATE_RANGE_FROM and d < DATE_RANGE_FROM:
            continue
        if DATE_RANGE_TO and d > DATE_RANGE_TO:
            continue
        out.append(ds)
    return out


async def probe() -> tuple[bool | None, Path, str, str | None]:
    """Iterate MONTHS_TO_CHECK in order; stop at first month with slots.

    Returns (available, screenshot, body_preview, hit_month_dateStr).
        available=True : at least one month had slots; hit_month names it
        available=False: every month checked was empty
        available=None : at least one month was inconclusive
    """
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
            ],
        )
        ctx = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0.0.0 Safari/537.36"
            ),
            locale="en-CA",
            viewport={"width": 1280, "height": 1600},
            extra_http_headers={"Accept-Language": "en-CA,en;q=0.9,de;q=0.8"},
        )
        await ctx.add_init_script(
            "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
        )
        page = await ctx.new_page()
        try:
            global MONTHS_TO_CHECK
            MONTHS_TO_CHECK = get_months_to_check()
            last_shot: Path | None = None
            last_body: str = ""
            for date_str in MONTHS_TO_CHECK:
                available, shot, body = await _check_one_month(page, date_str)
                if available is True:
                    return True, shot, body, date_str
                if available is None:
                    return None, shot, body, date_str
                # empty — discard this shot, keep the latest one for context
                if last_shot is not None:
                    try:
                        last_shot.unlink(missing_ok=True)
                    except Exception:
                        pass
                last_shot, last_body = shot, body
            return False, last_shot or shot, last_body, None
        finally:
            await browser.close()


async def main() -> None:
    if not BOT_TOKEN or not CHAT_ID:
        print("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID in .env", flush=True)
        sys.exit(1)
    if not TWOCAPTCHA_KEY:
        print("Missing TWOCAPTCHA_API_KEY in .env", flush=True)
        sys.exit(1)

    last = STATE_FILE.read_text().strip() if STATE_FILE.exists() else ""
    print(f"[{datetime.now():%F %T}] monitor started; last state={last!r}", flush=True)
    _dashboard.init_db(DB_FILE)
    try:
        await telegram_send(
            f"visa-monitor v3 (with CAPTCHA solver) started at {datetime.now():%F %T}"
        )
    except Exception:
        pass

    uncertain_streak = 0
    cycle = 0
    while True:
        shot: Path | None = None
        cycle += 1
        cycle_started = time.time()
        cycle_state = "ERROR"
        cycle_hit_month: str | None = None
        cycle_note: str | None = None
        try:
            available, shot, body, hit_month = await probe()
            now = f"{datetime.now():%F %T}"
            cycle_hit_month = hit_month
            if available is True:
                cycle_state = "AVAILABLE"
            elif available is False:
                cycle_state = "EMPTY"
            else:
                cycle_state = "UNCERTAIN"

            if available is None:
                uncertain_streak += 1
                print(f"[{now}] UNCERTAIN (streak={uncertain_streak})", flush=True)
                if uncertain_streak in (1, 5, 25, 100):
                    snippet = body.strip() or "(empty body)"
                    await telegram_send(
                        f"Probe uncertain at {now} (streak {uncertain_streak}). "
                        f"Body preview:\n\n{snippet[:800]}",
                        shot,
                    )
            else:
                if uncertain_streak > 0:
                    await telegram_send(
                        f"Probe back to normal at {now} after {uncertain_streak} "
                        f"uncertain attempt(s)."
                    )
                    uncertain_streak = 0

                state = "AVAILABLE" if available else "EMPTY"
                print(f"[{now}] {state} hit_month={hit_month}", flush=True)
                if available and last != "AVAILABLE":
                    in_range = _extract_in_range_dates_from_body(body or "")
                    if in_range:
                        days_pretty = ", ".join(in_range[:5])
                        first_day = in_range[0]
                        day_url = DAY_URL_TEMPLATE.format(date_str=first_day)
                        msg = (
                            f"Toronto DE consulate: SLOT OPEN!\n"
                            f"Dates available: {days_pretty}"
                            f"{' (+more)' if len(in_range) > 5 else ''}\n"
                            f"{now}\n"
                            f"Direct link to {first_day}:\n{day_url}"
                        )
                    else:
                        hit_url = URL_TEMPLATE.format(
                            date_str=hit_month or MONTHS_TO_CHECK[0]
                        )
                        msg = (
                            f"Toronto DE consulate: SLOT OPEN in {hit_month}!\n"
                            f"{now}\nOpen month: {hit_url}"
                        )
                    await telegram_send(msg, shot)
                elif not available and last == "AVAILABLE":
                    await telegram_send(f"Slot disappeared at {now}. Resuming watch.")

                last = state
                STATE_FILE.write_text(state)
        except Exception as e:
            print(f"[{datetime.now():%F %T}] error: {e!r}", flush=True)
            cycle_state = "ERROR"
            cycle_note = repr(e)[:200]
            try:
                await telegram_send(f"Visa monitor error: {e!r}")
            except Exception:
                pass
        finally:
            try:
                duration_ms = int((time.time() - cycle_started) * 1000)
                cycle_id = _dashboard.log_cycle(
                    DB_FILE, cycle_state,
                    hit_month=cycle_hit_month,
                    duration_ms=duration_ms,
                    note=cycle_note,
                )
                if shot is not None and shot.exists():
                    target = DEBUG_DIR / f"cycle_{cycle_id}.png"
                    try:
                        shot.replace(target)
                        (HERE / "dashboard_latest.png").write_bytes(target.read_bytes())
                        for old in sorted(DEBUG_DIR.glob("cycle_*.png"))[:-100]:
                            try:
                                old.unlink(missing_ok=True)
                            except Exception:
                                pass
                    except Exception as e:
                        print(f"  shot save failed: {e!r}", flush=True)
                        try:
                            shot.unlink(missing_ok=True)
                        except Exception:
                            pass
                balance = _dashboard.fetch_2captcha_balance(TWOCAPTCHA_KEY)
                _dashboard.render_dashboard(
                    DB_FILE, DASHBOARD_FILE,
                    twocaptcha_balance=balance,
                    months_checked=MONTHS_TO_CHECK,
                )
            except Exception as e:
                print(f"  dashboard update failed: {e!r}", flush=True)

        sleep_for = POLL_SECONDS + random.randint(-JITTER_SECONDS, JITTER_SECONDS)
        await asyncio.sleep(sleep_for)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("stopped", flush=True)
