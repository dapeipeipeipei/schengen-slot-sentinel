"""Adversarial booking tests:
  B1: form with weird/snake_case field names (family_name, given_name, ...)
  B3: intermediate time-selection page between calendar and form

Doesn't touch real diplo.de or 2Captcha.
"""

from __future__ import annotations

import asyncio
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlparse

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from playwright.async_api import async_playwright

import monitor


MOCK_PORT = 8766
MOCK_BASE = f"http://localhost:{MOCK_PORT}"

monitor.URL_TEMPLATE = MOCK_BASE + "/__unused__?dateStr={date_str}"


async def _fake_send(text, photo=None, silent=False):
    print(f"  TG(mock): {text[:120]}", flush=True)


monitor.telegram_send = _fake_send

import book

book.monitor.telegram_send = _fake_send


FAKE_INFO = {
    "lastname": "TESTLAST",
    "firstname": "TESTFIRST",
    "email": "x@y.com",
    "emailRepeat": "x@y.com",
    "phone": "+11234567890",
    "dateOfBirth": "01.01.1990",
    "passportNumber": "PN12345",
    "nationality": "Atlantis",
    "numberOfApplicants": "1",
    "reasonForTravel": "Tourism",
}


# Scenario B1 — weird field names
B1_CAL = """<html><body><h1>cal</h1>
<a href="/b1/appointment_showForm?date=29.04.2026&time=09:00">09:00</a>
</body></html>"""

B1_FORM = """<html><body><h1>form</h1>
<form action="/b1/book" method="post">
  <input type="text" name="family_name">
  <input type="text" name="given_name">
  <input type="text" name="mailaddress">
  <input type="text" name="mailaddressConfirm">
  <input type="text" name="tel">
  <input type="text" name="birth_date">
  <input type="text" name="passportNo">
  <input type="text" name="nationality_of_applicant">
  <input type="text" name="applicantCount">
  <input type="text" name="purpose_of_travel">
  <input type="submit" value="Continue">
</form>
</body></html>"""

B1_SUCCESS = "<html><body>successfully booked. an email has been sent.</body></html>"
B1_INCOMPLETE = "<html><body>error: missing required fields</body></html>"


# Scenario B3 — intermediate time selection page
B3_CAL = """<html><body><h1>cal</h1>
<a href="/b3/appointment_showForm?date=29.04.2026">29 (multiple times)</a>
</body></html>"""

B3_TIME_SELECT = """<html><body><h1>Pick a time</h1>
<a href="/b3/appointment_book?date=29.04.2026&time=09:00">09:00</a>
<a href="/b3/appointment_book?date=29.04.2026&time=10:00">10:00</a>
<a href="/b3/appointment_book?date=29.04.2026&time=11:00">11:00</a>
</body></html>"""

B3_FORM = """<html><body><h1>form</h1>
<form action="/b3/finalbook" method="post">
  <input type="text" name="lastname">
  <input type="text" name="firstname">
  <input type="text" name="email">
  <input type="text" name="emailRepeat">
  <input type="text" name="phone">
  <input type="text" name="dateOfBirth">
  <input type="text" name="passportNumber">
  <input type="text" name="nationality">
  <input type="text" name="numberOfApplicants">
  <input type="text" name="reasonForTravel">
  <input type="submit" value="Continue">
</form>
</body></html>"""

B3_SUCCESS = "<html><body>thank you. successfully booked.</body></html>"


received: dict[str, dict[str, str]] = {"b1": {}, "b3": {}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"  MOCK: {self.command} {self.path}", flush=True)

    REQUIRED_B1 = {
        "family_name", "given_name", "mailaddress", "mailaddressConfirm",
        "tel", "birth_date", "passportNo", "nationality_of_applicant",
        "applicantCount", "purpose_of_travel",
    }
    REQUIRED_B3 = {
        "lastname", "firstname", "email", "emailRepeat", "phone",
        "dateOfBirth", "passportNumber", "nationality",
        "numberOfApplicants", "reasonForTravel",
    }

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/b1/showMonth":
            self._send(B1_CAL)
        elif path == "/b1/appointment_showForm":
            self._send(B1_FORM)
        elif path == "/b3/showMonth":
            self._send(B3_CAL)
        elif path == "/b3/appointment_showForm":
            self._send(B3_TIME_SELECT)
        elif path == "/b3/appointment_book":
            self._send(B3_FORM)
        else:
            self._send("not found", 404)

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        fields = {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}
        if path == "/b1/book":
            received["b1"] = fields
            missing = [k for k in self.REQUIRED_B1 if not fields.get(k)]
            if missing:
                print(f"  MOCK B1: missing fields {missing}", flush=True)
                self._send(B1_INCOMPLETE)
            else:
                self._send(B1_SUCCESS)
        elif path == "/b3/finalbook":
            received["b3"] = fields
            missing = [k for k in self.REQUIRED_B3 if not fields.get(k)]
            if missing:
                print(f"  MOCK B3: missing fields {missing}", flush=True)
                self._send("<html><body>error</body></html>")
            else:
                self._send(B3_SUCCESS)
        else:
            self._send("not found", 404)

    def _send(self, body: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())


def run_mock() -> None:
    HTTPServer(("127.0.0.1", MOCK_PORT), Handler).serve_forever()


async def run_scenario(label: str, start_url: str) -> tuple[bool, str]:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        ctx = await browser.new_context()
        page = await ctx.new_page()
        await page.goto(start_url, wait_until="networkidle")
        success, msg, _ = await book.book_now(page, FAKE_INFO)
        await browser.close()
        return success, msg


async def main() -> int:
    print(f"starting adversarial mock server on :{MOCK_PORT}", flush=True)
    Thread(target=run_mock, daemon=True).start()
    await asyncio.sleep(0.3)

    print("\n========= B1: weird field names =========", flush=True)
    s1, m1 = await run_scenario("B1", f"{MOCK_BASE}/b1/showMonth")
    fields_b1 = {k: v for k, v in received["b1"].items() if v}
    print(f"\n  fields received with non-empty value: {len(fields_b1)}/10")
    for k in Handler.REQUIRED_B1:
        v = received["b1"].get(k, "")
        mark = "✓" if v else "✗"
        print(f"    {mark} {k:30s} = {v!r}")
    print(f"  book result: success={s1} msg={m1[:100]}")

    print("\n========= B3: intermediate time-selection =========", flush=True)
    s3, m3 = await run_scenario("B3", f"{MOCK_BASE}/b3/showMonth")
    fields_b3 = {k: v for k, v in received["b3"].items() if v}
    print(f"\n  fields received with non-empty value: {len(fields_b3)}/10")
    for k in Handler.REQUIRED_B3:
        v = received["b3"].get(k, "")
        mark = "✓" if v else "✗"
        print(f"    {mark} {k:30s} = {v!r}")
    print(f"  book result: success={s3} msg={m3[:100]}")

    print("\n========= verdict =========")
    print(f"  B1 weird fields:    {'PASS' if s1 else 'FAIL'}")
    print(f"  B3 time selection:  {'PASS' if s3 else 'FAIL'}")
    return 0 if (s1 and s3) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
