"""End-to-end smoke test for book.py against a localhost mock that
simulates: calendar with one slot -> booking form -> success page.

Doesn't touch diplo.de or 2Captcha. Doesn't send real Telegrams.
Doesn't read your real personal.json.
"""

from __future__ import annotations

import asyncio
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from urllib.parse import parse_qs

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from playwright.async_api import async_playwright

import monitor


MOCK_PORT = 8765
MOCK_BASE = f"http://localhost:{MOCK_PORT}"

# Patch URL template so anything in book/monitor that builds a URL hits mock
monitor.URL_TEMPLATE = MOCK_BASE + "/appointment_showMonth.do?dateStr={date_str}"
monitor.MONTHS_TO_CHECK = ["29.04.2026"]


# Patch telegram_send to a no-op print so test doesn't spam your phone
async def _fake_send(text, photo=None, silent=False):
    print(f"  TELEGRAM(mocked): {text[:140]}", flush=True)


monitor.telegram_send = _fake_send

import book

book.monitor.telegram_send = _fake_send


FAKE_INFO = {
    "lastname": "TEST_LAST",
    "firstname": "TEST_FIRST",
    "email": "test@example.com",
    "emailRepeat": "test@example.com",
    "phone": "+11234567890",
    "dateOfBirth": "01.01.1990",
    "passportNumber": "TEST123",
    "nationality": "TestLand",
    "numberOfApplicants": "1",
    "reasonForTravel": "Tourism",
}


CALENDAR_HTML = """<!DOCTYPE html>
<html><body>
<h1>Schengen Visa - short stay</h1>
<table class="month">
  <tr>
    <td>Mon</td><td>Tue</td><td>Wed</td><td>Thu</td><td>Fri</td>
  </tr>
  <tr>
    <td>27</td>
    <td>28</td>
    <td>29 <a href="/appointment_showForm.do?date=29.04.2026&time=10:00">10:00</a></td>
    <td>30</td>
    <td></td>
  </tr>
</table>
</body></html>"""

BOOKING_FORM_HTML = """<!DOCTYPE html>
<html><body>
<h1>Booking form</h1>
<form id="booking" name="booking" action="/book" method="post">
  <p>Last name: <input type="text" name="lastname" id="lastname"></p>
  <p>First name: <input type="text" name="firstname" id="firstname"></p>
  <p>Email: <input type="text" name="email" id="email"></p>
  <p>Email repeat: <input type="text" name="emailRepeat" id="emailRepeat"></p>
  <p>Phone: <input type="text" name="phone" id="phone"></p>
  <p>Date of birth: <input type="text" name="dateOfBirth" id="dateOfBirth"></p>
  <p>Passport: <input type="text" name="passportNumber" id="passportNumber"></p>
  <p>Nationality: <input type="text" name="nationality" id="nationality"></p>
  <p>Applicants: <input type="text" name="numberOfApplicants" id="numberOfApplicants"></p>
  <p>Reason: <input type="text" name="reasonForTravel" id="reasonForTravel"></p>
  <input type="submit" value="Continue" name="submit_btn">
</form>
</body></html>"""

SUCCESS_HTML = """<!DOCTYPE html>
<html><body>
<h1>Confirmation</h1>
<p>Thank you, your appointment has been successfully booked.
An email has been sent to confirm.</p>
</body></html>"""


received: dict[str, str] = {}


class MockHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"  MOCK: {self.command} {self.path}", flush=True)

    def do_GET(self):
        if "/appointment_showMonth" in self.path:
            self._send(CALENDAR_HTML)
        elif "/appointment_showForm" in self.path:
            self._send(BOOKING_FORM_HTML)
        else:
            self._send("not found", status=404)

    def do_POST(self):
        if "/book" in self.path:
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            received["raw_body"] = raw
            for k, vlist in parse_qs(raw, keep_blank_values=True).items():
                received[k] = vlist[0] if vlist else ""
            self._send(SUCCESS_HTML)
        else:
            self._send("not found", status=404)

    def _send(self, body: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())


def run_mock() -> None:
    HTTPServer(("127.0.0.1", MOCK_PORT), MockHandler).serve_forever()


async def main() -> int:
    print(f"starting mock server on :{MOCK_PORT}", flush=True)
    Thread(target=run_mock, daemon=True).start()
    await asyncio.sleep(0.3)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        ctx = await browser.new_context()
        page = await ctx.new_page()

        await page.goto(
            MOCK_BASE + "/appointment_showMonth.do?dateStr=29.04.2026",
            wait_until="networkidle",
        )

        slots = await page.query_selector_all('a[href*="appointment_showForm"]')
        print(f"\n[1] calendar loaded; slot links found: {len(slots)}", flush=True)
        if not slots:
            print("FAIL: no slot links on calendar.")
            return 1

        print("\n[2] running book.book_now(page, FAKE_INFO)", flush=True)
        success, msg, shot = await book.book_now(page, FAKE_INFO)

        print(f"\n[3] result:", flush=True)
        print(f"    success = {success}")
        print(f"    msg     = {msg}")
        print(f"    shot    = {shot.name if shot else None}")

        print(f"\n[4] received form fields on mock /book POST:", flush=True)
        for k, v in received.items():
            if k != "raw_body":
                print(f"    {k!s:24s} = {v!r}")

        await browser.close()

        ok = (
            success
            and received.get("lastname") == FAKE_INFO["lastname"]
            and received.get("email") == FAKE_INFO["email"]
            and received.get("dateOfBirth") == FAKE_INFO["dateOfBirth"]
        )
        print("\n[5] verdict:", "PASS ✓" if ok else "FAIL ✗")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
