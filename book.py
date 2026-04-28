"""book.py — auto-booker for the Toronto German consulate Schengen slot.

Polls the same way monitor.py does. The instant a slot is detected in any
month in MONTHS_TO_CHECK, kicks off the booking flow:
    1. click the first slot link on the calendar
    2. follow any time-selection step
    3. solve any CAPTCHAs along the way (2Captcha)
    4. fill the booking form using personal.json (best-effort field matching)
    5. click submit
    6. capture the result page and DM the outcome via Telegram

Exits after exactly ONE booking attempt (success OR failure) so the script
won't keep poking the consulate. All intermediate HTML/screenshots are
saved into ./debug/ so a partial failure can be picked up by the user
within seconds.

Run only AFTER you have a personal.json filled in. Stop monitor.py first
to avoid two scripts hammering diplo.de from the same IP.
"""

from __future__ import annotations

import asyncio
import json
import random
import sys
import time
from datetime import datetime
from pathlib import Path

import _dashboard

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from playwright.async_api import Page, async_playwright

import monitor


HERE = Path(__file__).resolve().parent
DEBUG_DIR = HERE / "debug"
DEBUG_DIR.mkdir(exist_ok=True)
PERSONAL_FILE = HERE / "personal.json"


# JSON key -> substrings to look for in form field name/id, normalized to
# lowercase alphanumeric (haystack also normalized so underscores/hyphens
# don't break matches).
FIELD_ALIASES = {
    "lastname": ["lastname", "nachname", "familyname", "surname", "family"],
    "firstname": ["firstname", "vorname", "givenname", "given", "forename"],
    "email": ["email", "e-mail", "mail"],
    "emailRepeat": ["emailrepeat", "emailconfirm", "emailrepeat", "email2",
                    "mailconfirm", "mailrepeat", "confirmemail", "repeatemail"],
    "phone": ["phone", "telefon", "telephone", "tel", "mobile"],
    "dateOfBirth": ["dateofbirth", "birthdate", "birth_date", "dob",
                    "geburtsdatum", "birth"],
    "passportNumber": ["passportnumber", "passport", "passnr", "passid"],
    "nationality": ["nationality", "nationalitaet", "staatsangehoerigkeit",
                    "citizenship"],
    "numberOfApplicants": ["numberofapplicants", "applicants", "applicant",
                           "anzahlpersonen"],
    "reasonForTravel": ["reasonfortravel", "reason", "purpose", "reisezweck"],
}


def _norm(s: str) -> str:
    return "".join(c for c in (s or "").lower() if c.isalnum())


def load_personal() -> dict[str, str]:
    if not PERSONAL_FILE.exists():
        sys.exit(
            f"Missing {PERSONAL_FILE}. Copy personal.json.example -> "
            f"personal.json, fill it in, then re-run."
        )
    raw = json.loads(PERSONAL_FILE.read_text(encoding="utf-8"))
    return {k: str(v) for k, v in raw.items() if not k.startswith("_") and v}


def stamp(prefix: str, ext: str) -> Path:
    return DEBUG_DIR / f"book_{prefix}_{datetime.now():%Y%m%d_%H%M%S}.{ext}"


async def _fill_one(el, value: str, tag: str) -> bool:
    try:
        if tag == "select":
            try:
                await el.select_option(label=value)
            except Exception:
                await el.select_option(value=value)
        else:
            await el.fill("")
            await el.type(value, delay=20)
        return True
    except Exception as e:
        print(f"  fill failed: {e!r}", flush=True)
        return False


async def fill_form_smart(
    page: Page, info: dict[str, str]
) -> list[tuple[str, str]]:
    """Iterate visible form controls; for each, try to match against FIELD_ALIASES.
    Field names/ids are normalized (a-z0-9 only) so underscored or kebab-cased
    forms still match. Tier-2 pass handles `*Confirm`/`*Repeat` fields whose
    primary alias was already consumed by a sibling field."""
    elements = await page.query_selector_all("input, select, textarea")
    filled: list[tuple[str, str]] = []
    used: set[str] = set()
    deferred: list[tuple[object, str, str]] = []

    norm_aliases = {k: [_norm(a) for a in v] for k, v in FIELD_ALIASES.items()}

    for el in elements:
        try:
            tag = (await el.evaluate("e => e.tagName.toLowerCase()")) or ""
            type_ = (await el.get_attribute("type") or "").lower()
        except Exception:
            continue
        if type_ in ("hidden", "submit", "button", "checkbox", "radio", "image", "file"):
            continue
        name = await el.get_attribute("name") or ""
        id_ = await el.get_attribute("id") or ""
        haystack = _norm(name) + _norm(id_)
        matched_key: str | None = None
        for json_key, aliases in norm_aliases.items():
            if json_key in used or json_key not in info:
                continue
            if any(a and a in haystack for a in aliases):
                matched_key = json_key
                break
        if matched_key:
            if await _fill_one(el, info[matched_key], tag):
                filled.append((name or id_ or "?", matched_key))
                used.add(matched_key)
        else:
            deferred.append((el, name, haystack))

    # Tier 2: heuristics for fields the alias scan missed.
    for el, name, haystack in deferred:
        # email confirmation pattern: hint "mail" or "email" + "confirm"/"repeat"/"again"/"2"
        if (
            "emailRepeat" in info
            and "emailRepeat" not in used
            and any(h in haystack for h in ("mail", "email"))
            and any(h in haystack for h in ("confirm", "repeat", "again", "verify"))
            or (haystack.endswith("2") and any(h in haystack for h in ("mail", "email")))
        ):
            if await _fill_one(el, info["emailRepeat"], "input"):
                filled.append((name or "?", "emailRepeat"))
                used.add("emailRepeat")
    return filled


async def _click_first_open_time_on_day_detail(page: Page) -> tuple[bool, str]:
    """On a `appointment_showDay` page, find the first time block that is NOT
    marked 'All appointments for this period are taken' and click its booking
    control. Returns (clicked, message)."""
    url = page.url or ""
    if "appointment_showDay" not in url:
        return False, "not on day-detail page"
    handle = await page.evaluate_handle(
        """() => {
            const headers = Array.from(document.querySelectorAll('h4'));
            for (const h of headers) {
                const ht = (h.innerText || '').trim();
                if (!/\\d{2}:\\d{2}/.test(ht)) continue;
                let block = h.parentElement;
                for (let i = 0; i < 4 && block; i++) {
                    const txt = (block.innerText || '').toLowerCase();
                    if (txt.includes('all appointments') && txt.includes('taken')) {
                        break;
                    }
                    const btn = block.querySelector(
                        'a[href*="appointment_book"], '
                        + 'a[href*="appointment_showForm"], '
                        + 'input[type="submit"][value]:not([value*="View"]):not([value*="Cancel"]):not([value*="Refresh"])'
                    );
                    if (btn) return btn;
                    block = block.parentElement;
                }
            }
            return null;
        }"""
    )
    elem = handle.as_element() if hasattr(handle, "as_element") else None
    if elem is None:
        return False, "day-detail page reached but every time block reads 'all taken' — race lost"
    await elem.click()
    return True, "clicked first open time slot on day-detail"


async def book_now(
    page: Page, info: dict[str, str]
) -> tuple[bool, str, Path | None]:
    """Page is on a calendar with at least one slot. Run full booking flow.
    Returns (success, message, screenshot_path).
    """
    print("  BOOK: starting", flush=True)

    slot = await page.query_selector(monitor.SLOT_LINK_SELECTOR)
    if not slot:
        return False, "no slot link on page (race condition?)", None
    href = await slot.get_attribute("href")
    print(f"  BOOK: clicking slot href={href}", flush=True)
    await monitor.telegram_send(f"Booking — clicking slot link:\n{href}")

    cal_html = stamp("01_calendar", "html")
    cal_html.write_text(await page.content(), encoding="utf-8")

    await slot.click()
    try:
        await page.wait_for_load_state("networkidle", timeout=60_000)
    except Exception:
        pass

    if await monitor._on_captcha_page(page):
        print("  BOOK: CAPTCHA after slot click", flush=True)
        if not await monitor._solve_and_submit(page):
            shot = stamp("02_captcha_failed", "png")
            await page.screenshot(path=str(shot), full_page=True)
            return False, "CAPTCHA failed after slot click", shot

    step1_html = stamp("02_after_slot_click", "html")
    step1_html.write_text(await page.content(), encoding="utf-8")
    step1_shot = stamp("02_after_slot_click", "png")
    await page.screenshot(path=str(step1_shot), full_page=True)
    await monitor.telegram_send("Booking step 2 — after slot click", step1_shot)

    # Some categories present an interim time-selection screen; click first.
    time_links = await page.query_selector_all(
        'a[href*="appointment_book"], '
        'a[href*="appointment_showForm"][href*="time"], '
        'input[name*="time"][type="submit"]'
    )
    if time_links:
        print(f"  BOOK: time options={len(time_links)}; clicking first", flush=True)
        await time_links[0].click()
        try:
            await page.wait_for_load_state("networkidle", timeout=60_000)
        except Exception:
            pass
        if await monitor._on_captcha_page(page):
            if not await monitor._solve_and_submit(page):
                shot = stamp("03_captcha_failed", "png")
                await page.screenshot(path=str(shot), full_page=True)
                return False, "CAPTCHA failed after time selection", shot

    form_html = stamp("03_form", "html")
    form_html.write_text(await page.content(), encoding="utf-8")
    form_shot = stamp("03_form", "png")
    await page.screenshot(path=str(form_shot), full_page=True)

    filled = await fill_form_smart(page, info)
    print(f"  BOOK: filled {len(filled)} fields: {filled}", flush=True)
    if not filled:
        return (
            False,
            f"no form fields matched. Form HTML saved as {form_html.name}",
            form_shot,
        )

    submit_btn = await page.query_selector(
        'input[type="submit"][value*="Continue" i], '
        'input[type="submit"][value*="Submit" i], '
        'input[type="submit"][value*="Book" i], '
        'input[type="submit"][value*="Buchen" i], '
        'input[type="submit"][value*="Weiter" i], '
        'input[type="submit"][value*="Reserve" i], '
        'input[type="submit"][value*="Reservieren" i], '
        'button[type="submit"]'
    )
    if not submit_btn:
        shot = stamp("04_no_submit", "png")
        await page.screenshot(path=str(shot), full_page=True)
        return (
            False,
            f"no submit button. Form HTML at {form_html.name}",
            shot,
        )

    pre_shot = stamp("05_pre_submit", "png")
    await page.screenshot(path=str(pre_shot), full_page=True)
    await monitor.telegram_send(
        f"Booking — about to submit. Filled keys: "
        f"{', '.join(j for _, j in filled)}",
        pre_shot,
    )

    print("  BOOK: clicking submit", flush=True)
    await submit_btn.click()
    try:
        await page.wait_for_load_state("networkidle", timeout=60_000)
    except Exception:
        pass

    if await monitor._on_captcha_page(page):
        print("  BOOK: CAPTCHA at submit step", flush=True)
        if not await monitor._solve_and_submit(page):
            shot = stamp("06_submit_captcha_failed", "png")
            await page.screenshot(path=str(shot), full_page=True)
            return False, "CAPTCHA failed on submit", shot

    final_shot = stamp("07_final", "png")
    await page.screenshot(path=str(final_shot), full_page=True)
    final_html = stamp("07_final", "html")
    final_html.write_text(await page.content(), encoding="utf-8")

    body = (await page.inner_text("body")).lower()
    success_markers = [
        "successfully booked",
        "appointment confirmed",
        "vielen dank",
        "thank you",
        "bestätigt",
        "you will receive",
        "an email has been sent",
        "termin wurde",
        "confirmation",
    ]
    if any(m in body for m in success_markers):
        return True, "BOOKING LOOKS SUCCESSFUL — check your email NOW", final_shot
    return (
        False,
        f"submitted but no success keywords. Final HTML at {final_html.name}",
        final_shot,
    )


async def main() -> None:
    info = load_personal()
    print(f"loaded personal keys={list(info.keys())}", flush=True)
    if not info:
        sys.exit("personal.json had no usable values. Aborting.")

    _dashboard.init_db(monitor.DB_FILE)

    try:
        await monitor.telegram_send(
            f"book.py started at {datetime.now():%F %T}; will auto-book on detection."
        )
    except Exception as e:
        print(f"startup DM failed: {e!r}", flush=True)

    cycle = 0
    while True:
        cycle += 1
        cycle_started = time.time()
        cycle_state = "ERROR"
        cycle_hit_month: str | None = None
        cycle_note: str | None = None
        final_shot: Path | None = None
        booked_done = False

        try:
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
                    hit_month: str | None = None
                    final_state: bool | None = False
                    for date_str in monitor.get_months_to_check():
                        available, shot, _body = await monitor._check_one_month(
                            page, date_str
                        )
                        if final_shot is not None and final_shot != shot:
                            try:
                                final_shot.unlink(missing_ok=True)
                            except Exception:
                                pass
                        final_shot = shot
                        if available is True:
                            hit_month = date_str
                            final_state = True
                            break
                        if available is None:
                            final_state = None
                            break

                    if final_state is True:
                        cycle_state = "AVAILABLE"
                        cycle_hit_month = hit_month
                    elif final_state is None:
                        cycle_state = "UNCERTAIN"
                    else:
                        cycle_state = "EMPTY"

                    if hit_month:
                        print(
                            f"\n!!! SLOT FOUND in {hit_month} — booking now !!!\n",
                            flush=True,
                        )
                        await monitor.telegram_send(
                            f"!!! SLOT detected in {hit_month}. Auto-booking now."
                        )
                        success, msg, book_shot = await book_now(page, info)
                        if book_shot is not None and book_shot.exists():
                            if final_shot is not None and final_shot != book_shot:
                                try:
                                    final_shot.unlink(missing_ok=True)
                                except Exception:
                                    pass
                            final_shot = book_shot
                        await monitor.telegram_send(
                            f"BOOKING RESULT: {'SUCCESS' if success else 'FAILED'}\n{msg}",
                            book_shot,
                        )
                        cycle_state = "BOOKED" if success else "BOOK_FAIL"
                        cycle_note = msg[:200]
                        booked_done = True
                    elif cycle_state == "UNCERTAIN":
                        await monitor.telegram_send(
                            f"book.py: probe inconclusive at {datetime.now():%F %T}; retrying."
                        )
                finally:
                    await browser.close()
        except Exception as e:
            print(f"[{datetime.now():%F %T}] error: {e!r}", flush=True)
            cycle_state = "ERROR"
            cycle_note = repr(e)[:200]
            try:
                await monitor.telegram_send(f"book.py error: {e!r}")
            except Exception:
                pass
        finally:
            try:
                duration_ms = int((time.time() - cycle_started) * 1000)
                cycle_id = _dashboard.log_cycle(
                    monitor.DB_FILE, cycle_state,
                    hit_month=cycle_hit_month,
                    duration_ms=duration_ms,
                    note=cycle_note,
                )
                if final_shot is not None and final_shot.exists():
                    target = monitor.DEBUG_DIR / f"cycle_{cycle_id}.png"
                    try:
                        final_shot.replace(target)
                        (HERE / "dashboard_latest.png").write_bytes(target.read_bytes())
                        for old in sorted(monitor.DEBUG_DIR.glob("cycle_*.png"))[:-100]:
                            try:
                                old.unlink(missing_ok=True)
                            except Exception:
                                pass
                    except Exception:
                        try:
                            final_shot.unlink(missing_ok=True)
                        except Exception:
                            pass
                balance = _dashboard.fetch_2captcha_balance(monitor.TWOCAPTCHA_KEY)
                _dashboard.render_dashboard(
                    monitor.DB_FILE, monitor.DASHBOARD_FILE,
                    twocaptcha_balance=balance,
                    months_checked=monitor.MONTHS_TO_CHECK,
                )
            except Exception as e:
                print(f"  dashboard update failed: {e!r}", flush=True)

        if booked_done:
            print(f"\nfinished: state={cycle_state} note={cycle_note}", flush=True)
            return

        sleep_for = monitor.POLL_SECONDS + random.randint(
            -monitor.JITTER_SECONDS, monitor.JITTER_SECONDS
        )
        print(
            f"[{datetime.now():%F %T}] cycle {cycle} {cycle_state}; sleeping {sleep_for}s",
            flush=True,
        )
        await asyncio.sleep(sleep_for)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("stopped", flush=True)
