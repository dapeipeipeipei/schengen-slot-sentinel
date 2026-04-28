"""panel.py — Flask control panel for visa-monitor.

Runs at http://localhost:8080. Lets the user start/stop monitor.py and
book.py, edit poll settings (writes config.toml), tail logs over SSE,
and run a few diagnostic tools (Telegram test, 2Captcha balance, CSV
export, debug-screenshot cleanup).

Stays out of the way: monitor.py / book.py remain runnable standalone.
This module only orchestrates subprocesses and reads files.
"""
from __future__ import annotations

import csv
import io
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx
import psutil
from flask import (
    Flask,
    Response,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    stream_with_context,
    url_for,
)


HERE = Path(__file__).resolve().parent
LOGS_DIR = HERE / "logs"
LOGS_DIR.mkdir(exist_ok=True)
DEBUG_DIR = HERE / "debug"
STATE_FILE = HERE / "panel_state.json"
CONFIG_FILE = HERE / "config.toml"
DB_FILE = HERE / "events.db"
DASHBOARD_FILE = HERE / "dashboard.html"
ENV_FILE = HERE / ".env"

SCRIPTS = {
    "monitor": {"file": "monitor.py", "log": LOGS_DIR / "monitor.log"},
    "book":    {"file": "book.py",    "log": LOGS_DIR / "book.log"},
}


# ----------------------- env / state helpers -----------------------

def _load_env() -> dict[str, str]:
    out: dict[str, str] = {}
    if not ENV_FILE.exists():
        return out
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip("'\"")
    return out


def _empty_state() -> dict:
    return {
        name: {"pid": None, "started_at": None, "log": str(spec["log"].relative_to(HERE)).replace("\\", "/")}
        for name, spec in SCRIPTS.items()
    }


def _load_state() -> dict:
    if not STATE_FILE.exists():
        return _empty_state()
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return _empty_state()
    base = _empty_state()
    for name in base:
        if name in data and isinstance(data[name], dict):
            base[name].update({k: data[name].get(k) for k in ("pid", "started_at", "log") if k in data[name]})
    return base


def _save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _is_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        p = psutil.Process(int(pid))
        # zombie/dead processes still exist as Process objects
        if not p.is_running():
            return False
        if p.status() == psutil.STATUS_ZOMBIE:
            return False
        return True
    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
        return False


def _reap_orphans(state: dict) -> dict:
    """If a recorded PID isn't actually alive any more, clear it."""
    changed = False
    for name, info in state.items():
        if info.get("pid") and not _is_alive(info["pid"]):
            info["pid"] = None
            info["started_at"] = None
            changed = True
    if changed:
        _save_state(state)
    return state


# --------------------------- start / stop ---------------------------

def _start_script(name: str) -> tuple[bool, str]:
    if name not in SCRIPTS:
        return False, f"unknown script {name!r}"
    state = _reap_orphans(_load_state())
    if _is_alive(state[name]["pid"]):
        return False, f"{name} already running (pid {state[name]['pid']})"

    spec = SCRIPTS[name]
    log_path: Path = spec["log"]
    log_path.parent.mkdir(exist_ok=True)
    # append so history survives across restarts; rotate by truncating in /logs UI if needed
    log_fh = log_path.open("ab", buffering=0)
    try:
        log_fh.write(f"\n=== panel start {datetime.now().isoformat()} ===\n".encode("utf-8"))
    except Exception:
        pass

    creationflags = 0
    start_new_session = False
    if os.name == "nt":
        # Detach so the child survives if panel.py exits, and put it in its own
        # process group so we can signal it cleanly without taking ourselves down.
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        start_new_session = True

    try:
        proc = subprocess.Popen(
            [sys.executable, "-u", str(HERE / spec["file"])],
            cwd=str(HERE),
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=creationflags,
            start_new_session=start_new_session,
            close_fds=True,
        )
    except Exception as e:
        log_fh.close()
        return False, f"failed to spawn {name}: {e!r}"

    state[name]["pid"] = proc.pid
    state[name]["started_at"] = datetime.now().isoformat(timespec="seconds")
    state[name]["log"] = str(log_path.relative_to(HERE)).replace("\\", "/")
    _save_state(state)
    return True, f"{name} started (pid {proc.pid})"


def _stop_script(name: str) -> tuple[bool, str]:
    if name not in SCRIPTS:
        return False, f"unknown script {name!r}"
    state = _reap_orphans(_load_state())
    pid = state[name].get("pid")
    if not pid:
        return False, f"{name} is not running"
    if not _is_alive(pid):
        state[name]["pid"] = None
        state[name]["started_at"] = None
        _save_state(state)
        return True, f"{name} was already gone (cleared pid {pid})"

    try:
        parent = psutil.Process(int(pid))
        children = parent.children(recursive=True)
        # Polite first.
        for p in [parent, *children]:
            try:
                p.terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        gone, alive = psutil.wait_procs([parent, *children], timeout=8)
        for p in alive:
            try:
                p.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    except psutil.NoSuchProcess:
        pass
    except Exception as e:
        return False, f"stop failed: {e!r}"
    finally:
        state[name]["pid"] = None
        state[name]["started_at"] = None
        _save_state(state)
    return True, f"{name} stopped"


# --------------------------- config.toml ---------------------------

def _read_config() -> dict:
    """Return current poll settings as seen by monitor.py."""
    defaults = {
        "months_to_check": [],
        "horizon_months": 2,
        "date_range_from": "",
        "date_range_to": "",
        "poll_seconds": 300,
        "jitter_seconds": 60,
    }
    if CONFIG_FILE.exists():
        try:
            import tomllib
            with CONFIG_FILE.open("rb") as f:
                cfg = tomllib.load(f)
            poll = cfg.get("poll", {}) or {}
            if isinstance(poll.get("months_to_check"), list):
                defaults["months_to_check"] = [str(m) for m in poll["months_to_check"]]
            if isinstance(poll.get("horizon_months"), int):
                defaults["horizon_months"] = int(poll["horizon_months"])
            if isinstance(poll.get("date_range_from"), str):
                defaults["date_range_from"] = poll["date_range_from"]
            if isinstance(poll.get("date_range_to"), str):
                defaults["date_range_to"] = poll["date_range_to"]
            if isinstance(poll.get("poll_seconds"), int):
                defaults["poll_seconds"] = int(poll["poll_seconds"])
            if isinstance(poll.get("jitter_seconds"), int):
                defaults["jitter_seconds"] = int(poll["jitter_seconds"])
        except Exception:
            pass
    return defaults


def _write_config(
    months: list[str],
    horizon_months: int,
    date_range_from: str,
    date_range_to: str,
    poll_seconds: int,
    jitter_seconds: int,
) -> None:
    months_quoted = ", ".join(f'"{m}"' for m in months) if months else ""
    body = [
        "# Written by panel.py /settings. Restart monitor.py / book.py to apply.\n",
        "[poll]",
    ]
    if months:
        body.append(f"months_to_check = [{months_quoted}]")
    else:
        body.append("# months_to_check = []  # empty -> use horizon_months instead")
    body.append(f"horizon_months = {int(horizon_months)}")
    body.append(f'date_range_from = "{date_range_from}"')
    body.append(f'date_range_to = "{date_range_to}"')
    body.append(f"poll_seconds = {int(poll_seconds)}")
    body.append(f"jitter_seconds = {int(jitter_seconds)}\n")
    CONFIG_FILE.write_text("\n".join(body), encoding="utf-8")


def _ddmmyyyy_to_html_date(s: str) -> str:
    """Convert '29.04.2026' -> '2026-04-29' for <input type=date>."""
    if not s:
        return ""
    try:
        dt = datetime.strptime(s.strip(), "%d.%m.%Y")
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return ""


def _html_date_to_ddmmyyyy(s: str) -> str:
    """Convert '2026-04-29' -> '29.04.2026'."""
    if not s:
        return ""
    try:
        dt = datetime.strptime(s.strip(), "%Y-%m-%d")
        return dt.strftime("%d.%m.%Y")
    except Exception:
        return ""


# ------------------------------ Flask ------------------------------

app = Flask(__name__, template_folder=str(HERE / "templates"))
app.secret_key = "visa-monitor-panel-local-only"


@app.route("/")
def index():
    state = _reap_orphans(_load_state())
    statuses = {
        name: {
            "running": _is_alive(info["pid"]),
            "pid": info["pid"],
            "started_at": info["started_at"],
        }
        for name, info in state.items()
    }
    has_dashboard = DASHBOARD_FILE.exists()
    return render_template("index.html", statuses=statuses, has_dashboard=has_dashboard)


@app.route("/dashboard")
def dashboard():
    if not DASHBOARD_FILE.exists():
        return "<p>dashboard.html not generated yet — run monitor.py at least once.</p>", 404
    return send_file(str(DASHBOARD_FILE))


@app.route("/dashboard_latest.png")
def dashboard_latest():
    p = HERE / "dashboard_latest.png"
    if not p.exists():
        abort(404)
    return send_file(str(p))


@app.route("/debug/<path:filename>")
def debug_file(filename: str):
    # serve only files inside DEBUG_DIR; reject any path that escapes
    try:
        target = (DEBUG_DIR / filename).resolve()
    except Exception:
        abort(400)
    debug_root = DEBUG_DIR.resolve()
    if not str(target).startswith(str(debug_root)):
        abort(403)
    if not target.exists() or not target.is_file():
        abort(404)
    return send_file(str(target))


@app.route("/start/<name>", methods=["POST"])
def start(name: str):
    ok, msg = _start_script(name)
    flash(msg, "success" if ok else "danger")
    return redirect(request.referrer or url_for("index"))


@app.route("/stop/<name>", methods=["POST"])
def stop(name: str):
    ok, msg = _stop_script(name)
    flash(msg, "success" if ok else "danger")
    return redirect(request.referrer or url_for("index"))


@app.route("/restart/<name>", methods=["POST"])
def restart(name: str):
    _stop_script(name)
    time.sleep(1)
    ok, msg = _start_script(name)
    flash(f"restart: {msg}", "success" if ok else "danger")
    return redirect(request.referrer or url_for("index"))


@app.route("/api/status")
def api_status():
    state = _reap_orphans(_load_state())
    return jsonify({
        name: {
            "running": _is_alive(info["pid"]),
            "pid": info["pid"],
            "started_at": info["started_at"],
        }
        for name, info in state.items()
    })


@app.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        raw = (request.form.get("months_to_check") or "").strip()
        months = [m.strip() for m in raw.split(",") if m.strip()]
        try:
            horizon_months = int(request.form.get("horizon_months", "2"))
            poll_seconds = int(request.form.get("poll_seconds", "300"))
            jitter_seconds = int(request.form.get("jitter_seconds", "60"))
        except ValueError:
            flash("horizon, poll_seconds, jitter_seconds must be integers", "danger")
            return redirect(url_for("settings"))
        date_range_from = _html_date_to_ddmmyyyy(
            request.form.get("date_range_from", "")
        )
        date_range_to = _html_date_to_ddmmyyyy(
            request.form.get("date_range_to", "")
        )
        if poll_seconds <= 0 or jitter_seconds < 0 or horizon_months < 0:
            flash(
                "poll_seconds must be > 0, jitter_seconds and horizon_months must be >= 0",
                "danger",
            )
            return redirect(url_for("settings"))
        if (
            date_range_from
            and date_range_to
            and datetime.strptime(date_range_from, "%d.%m.%Y")
            > datetime.strptime(date_range_to, "%d.%m.%Y")
        ):
            flash("date_range_from must be on or before date_range_to", "danger")
            return redirect(url_for("settings"))
        _write_config(
            months, horizon_months, date_range_from, date_range_to,
            poll_seconds, jitter_seconds,
        )
        flash("Saved. Restart monitor / book for changes to take effect.", "success")
        return redirect(url_for("settings"))

    cfg = _read_config()
    state = _reap_orphans(_load_state())
    statuses = {name: _is_alive(info["pid"]) for name, info in state.items()}
    return render_template(
        "settings.html",
        cfg=cfg,
        months_str=", ".join(cfg["months_to_check"]) if cfg["months_to_check"] else "",
        date_range_from_html=_ddmmyyyy_to_html_date(cfg["date_range_from"]),
        date_range_to_html=_ddmmyyyy_to_html_date(cfg["date_range_to"]),
        statuses=statuses,
        config_exists=CONFIG_FILE.exists(),
    )


@app.route("/logs")
def logs():
    return render_template("logs.html", scripts=list(SCRIPTS.keys()))


@app.route("/logs/stream")
def logs_stream():
    name = request.args.get("name", "monitor")
    if name not in SCRIPTS:
        abort(404)
    log_path: Path = SCRIPTS[name]["log"]

    def generate():
        # Send a hello so the client knows the stream is live.
        yield f"event: hello\ndata: tailing {log_path.name}\n\n"
        # Wait for file to exist.
        deadline = time.time() + 600
        while not log_path.exists() and time.time() < deadline:
            yield ": waiting-for-log\n\n"
            time.sleep(1)
        if not log_path.exists():
            yield "event: error\ndata: log file never appeared\n\n"
            return
        with log_path.open("r", encoding="utf-8", errors="replace") as f:
            # Seek to end-ish: replay last ~4KB so the user has context.
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 4096))
            backlog = f.read()
            if backlog:
                for line in backlog.splitlines():
                    yield f"data: {line}\n\n"
            last_ping = time.time()
            while True:
                line = f.readline()
                if line:
                    # SSE: each line of the message is data:; multiline gets
                    # one data: per line, and we strip the trailing newline.
                    yield f"data: {line.rstrip()}\n\n"
                else:
                    if time.time() - last_ping > 15:
                        yield ": keepalive\n\n"
                        last_ping = time.time()
                    time.sleep(0.5)

    return Response(stream_with_context(generate()), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/tools")
def tools():
    return render_template("tools.html")


@app.route("/tools/telegram_test", methods=["POST"])
def tools_telegram_test():
    env = _load_env()
    token = env.get("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat = env.get("TELEGRAM_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        return jsonify(ok=False, error="missing TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID in .env"), 400
    try:
        r = httpx.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": f"panel test @ {datetime.now():%F %T}"},
            timeout=20,
        )
        ok = r.status_code == 200 and r.json().get("ok") is True
        return jsonify(ok=ok, status=r.status_code, body=r.text[:400])
    except Exception as e:
        return jsonify(ok=False, error=repr(e)), 500


@app.route("/tools/captcha_balance", methods=["POST"])
def tools_captcha_balance():
    env = _load_env()
    key = env.get("TWOCAPTCHA_API_KEY") or os.getenv("TWOCAPTCHA_API_KEY", "")
    if not key:
        return jsonify(ok=False, error="missing TWOCAPTCHA_API_KEY in .env"), 400
    try:
        r = httpx.get(
            "https://2captcha.com/res.php",
            params={"key": key, "action": "getbalance", "json": 1},
            timeout=20,
        )
        data = r.json()
        if data.get("status") == 1:
            return jsonify(ok=True, balance=data.get("request"))
        return jsonify(ok=False, error=data.get("request") or r.text[:400])
    except Exception as e:
        return jsonify(ok=False, error=repr(e)), 500


@app.route("/tools/export_csv")
def tools_export_csv():
    if not DB_FILE.exists():
        return "events.db not found", 404
    try:
        conn = sqlite3.connect(str(DB_FILE))
        conn.row_factory = sqlite3.Row
        cur = conn.execute("SELECT * FROM cycles ORDER BY id ASC")
        rows = cur.fetchall()
    except Exception as e:
        return f"db read failed: {e!r}", 500
    finally:
        try:
            conn.close()
        except Exception:
            pass

    buf = io.StringIO()
    writer = csv.writer(buf)
    if rows:
        writer.writerow(rows[0].keys())
        for row in rows:
            writer.writerow([row[k] for k in row.keys()])
    else:
        writer.writerow(["id", "ts", "state", "hit_month", "duration_ms", "note"])

    fname = f"cycles_{datetime.now():%Y%m%d_%H%M%S}.csv"
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.route("/tools/clear_debug", methods=["POST"])
def tools_clear_debug():
    if not DEBUG_DIR.exists():
        return jsonify(ok=True, deleted=0, kept=0)
    shots = sorted(DEBUG_DIR.glob("cycle_*.png"))
    keep = set(shots[-10:])
    deleted = 0
    for p in shots:
        if p in keep:
            continue
        try:
            p.unlink()
            deleted += 1
        except Exception:
            pass
    return jsonify(ok=True, deleted=deleted, kept=len(keep))


# ------------------------------- main -------------------------------

def _startup_reap() -> None:
    state = _load_state()
    _reap_orphans(state)


if __name__ == "__main__":
    _startup_reap()
    # debug=False so the reloader doesn't double-spawn child processes.
    app.run(host="127.0.0.1", port=8080, debug=False, threaded=True)
