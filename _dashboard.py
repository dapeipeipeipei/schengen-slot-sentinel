"""Dashboard helpers for the visa monitor.
- SQLite log of every cycle
- HTML dashboard regenerated after each cycle (auto-refreshes in browser)
"""

from __future__ import annotations

import html as _html
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import httpx


# --- configuration -----------------------------------------------------------

PROJECT_NAME = "Visa Slot Monitor"
CONSULATE_LABEL = "Toronto German Consulate"
APPOINTMENT_TYPE = "Schengen short stay"
COST_PER_CYCLE_USD = 0.002  # rough 2captcha cost per cycle


# --- DB ---------------------------------------------------------------------


def init_db(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS cycles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            state TEXT NOT NULL,
            hit_month TEXT,
            duration_ms INTEGER NOT NULL DEFAULT 0,
            note TEXT
        )"""
    )
    conn.commit()
    conn.close()


def log_cycle(
    db_path: Path,
    state: str,
    hit_month: str | None = None,
    duration_ms: int = 0,
    note: str | None = None,
) -> int:
    conn = sqlite3.connect(db_path)
    cur = conn.execute(
        "INSERT INTO cycles (timestamp, state, hit_month, duration_ms, note) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            datetime.now().isoformat(timespec="seconds"),
            state,
            hit_month,
            duration_ms,
            note,
        ),
    )
    cid = cur.lastrowid
    conn.commit()
    conn.close()
    return cid


def fetch_2captcha_balance(api_key: str) -> str | None:
    if not api_key:
        return None
    try:
        r = httpx.get(
            "https://2captcha.com/res.php",
            params={"key": api_key, "action": "getbalance"},
            timeout=10,
        )
        txt = r.text.strip()
        if txt.startswith("ERROR"):
            return None
        return txt
    except Exception:
        return None


# --- helpers ----------------------------------------------------------------


_STATE_COLOR = {
    "AVAILABLE": "var(--c-available)",
    "EMPTY": "var(--c-empty)",
    "UNCERTAIN": "var(--c-uncertain)",
    "ERROR": "var(--c-error)",
    "BOOKED": "var(--c-booked)",
    "BOOK_FAIL": "var(--c-error)",
}


def _badge_class(state: str) -> str:
    return {
        "AVAILABLE": "available",
        "EMPTY": "empty",
        "UNCERTAIN": "uncertain",
        "ERROR": "error",
        "BOOKED": "booked",
        "BOOK_FAIL": "error",
    }.get(state, "empty")


def _esc(v) -> str:
    if v is None:
        return ""
    return _html.escape(str(v))


def _fmt_dt(iso: str) -> str:
    try:
        dt = datetime.fromisoformat(iso)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return iso


def _fmt_ago(iso: str, now: datetime | None = None) -> str:
    try:
        dt = datetime.fromisoformat(iso)
    except Exception:
        return iso
    now = now or datetime.now()
    delta = now - dt
    s = int(delta.total_seconds())
    if s < 0:
        return "just now"
    if s < 60:
        return f"{s}s ago"
    if s < 3600:
        return f"{s // 60}m ago"
    if s < 86400:
        h, rem = divmod(s, 3600)
        m, _ = divmod(rem, 60)
        return f"{h}h {m}m ago" if m else f"{h}h ago"
    d, rem = divmod(s, 86400)
    h, _ = divmod(rem, 3600)
    return f"{d}d {h}h ago" if h else f"{d}d ago"


def _fmt_uptime(secs: int) -> str:
    if secs < 0:
        secs = 0
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    if d:
        return f"{d}d {h}h {m}m"
    if h:
        return f"{h}h {m}m"
    return f"{m}m"


# --- SVG renderers ----------------------------------------------------------


def _render_timeline_24h(cycles_24h: list[sqlite3.Row], now: datetime) -> str:
    """SVG: a 24h horizontal strip with a colored dot for each cycle."""
    width = 1100
    height = 90
    pad_l, pad_r = 50, 20
    pad_t, pad_b = 20, 28
    inner_w = width - pad_l - pad_r
    inner_h = height - pad_t - pad_b
    start = now - timedelta(hours=24)
    span_s = 24 * 3600

    # baseline + hour ticks
    parts = [
        f'<svg viewBox="0 0 {width} {height}" preserveAspectRatio="none" '
        f'class="chart" xmlns="http://www.w3.org/2000/svg" role="img" '
        f'aria-label="24 hour cycle timeline">'
    ]
    parts.append(
        f'<rect x="{pad_l}" y="{pad_t}" width="{inner_w}" height="{inner_h}" '
        f'rx="6" ry="6" fill="var(--c-track)" />'
    )
    # hour ticks every 4h
    for i in range(0, 25, 4):
        x = pad_l + (i / 24) * inner_w
        label_dt = start + timedelta(hours=i)
        parts.append(
            f'<line x1="{x:.1f}" y1="{pad_t}" x2="{x:.1f}" '
            f'y2="{pad_t + inner_h}" stroke="var(--c-grid)" stroke-width="1" />'
        )
        parts.append(
            f'<text x="{x:.1f}" y="{height - 8}" text-anchor="middle" '
            f'font-size="10" fill="var(--c-muted)">{label_dt.strftime("%H:%M")}</text>'
        )
    # left label
    parts.append(
        f'<text x="{pad_l - 8}" y="{pad_t + inner_h / 2 + 4}" text-anchor="end" '
        f'font-size="10" fill="var(--c-muted)">last 24h</text>'
    )

    cy = pad_t + inner_h / 2
    for c in cycles_24h:
        try:
            ts = datetime.fromisoformat(c["timestamp"])
        except Exception:
            continue
        offset = (ts - start).total_seconds()
        if offset < 0 or offset > span_s:
            continue
        x = pad_l + (offset / span_s) * inner_w
        color = _STATE_COLOR.get(c["state"], "var(--c-empty)")
        title = (
            f"#{c['id']} · {c['state']} · {c['timestamp']}"
            + (f" · {c['hit_month']}" if c["hit_month"] else "")
        )
        parts.append(
            f'<circle cx="{x:.1f}" cy="{cy:.1f}" r="5" fill="{color}" '
            f'stroke="var(--c-bg-card)" stroke-width="1.5">'
            f'<title>{_esc(title)}</title></circle>'
        )

    parts.append("</svg>")
    return "".join(parts)


def _render_donut(counts: dict[str, int]) -> str:
    """SVG donut chart of state distribution."""
    size = 180
    cx = cy = size / 2
    r_outer = 78
    r_inner = 52
    total = sum(counts.values())
    parts = [
        f'<svg viewBox="0 0 {size} {size}" class="donut" '
        f'xmlns="http://www.w3.org/2000/svg" role="img" '
        f'aria-label="state distribution">'
    ]
    if total == 0:
        parts.append(
            f'<circle cx="{cx}" cy="{cy}" r="{(r_outer + r_inner) / 2}" '
            f'fill="none" stroke="var(--c-track)" stroke-width="{r_outer - r_inner}" />'
        )
        parts.append(
            f'<text x="{cx}" y="{cy + 4}" text-anchor="middle" font-size="12" '
            f'fill="var(--c-muted)">no data</text>'
        )
        parts.append("</svg>")
        return "".join(parts)

    order = ["EMPTY", "AVAILABLE", "UNCERTAIN", "ERROR"]
    import math

    start_angle = -math.pi / 2  # start at top
    stroke_w = r_outer - r_inner
    r_mid = (r_outer + r_inner) / 2
    for st in order:
        n = counts.get(st, 0)
        if n == 0:
            continue
        frac = n / total
        end_angle = start_angle + frac * 2 * math.pi
        large = 1 if frac > 0.5 else 0
        x1 = cx + r_mid * math.cos(start_angle)
        y1 = cy + r_mid * math.sin(start_angle)
        x2 = cx + r_mid * math.cos(end_angle)
        y2 = cy + r_mid * math.sin(end_angle)
        # When it is exactly 100% a single arc cannot draw a full circle;
        # fall back to a circle stroke.
        if frac >= 0.999:
            parts.append(
                f'<circle cx="{cx}" cy="{cy}" r="{r_mid}" fill="none" '
                f'stroke="{_STATE_COLOR.get(st, "var(--c-empty)")}" '
                f'stroke-width="{stroke_w}">'
                f'<title>{st}: {n} ({frac * 100:.0f}%)</title></circle>'
            )
        else:
            d = (
                f"M {x1:.2f} {y1:.2f} "
                f"A {r_mid:.2f} {r_mid:.2f} 0 {large} 1 {x2:.2f} {y2:.2f}"
            )
            parts.append(
                f'<path d="{d}" fill="none" stroke="'
                f'{_STATE_COLOR.get(st, "var(--c-empty)")}" '
                f'stroke-width="{stroke_w}" stroke-linecap="butt">'
                f'<title>{st}: {n} ({frac * 100:.0f}%)</title></path>'
            )
        start_angle = end_angle

    parts.append(
        f'<text x="{cx}" y="{cy - 4}" text-anchor="middle" font-size="22" '
        f'font-weight="600" fill="var(--c-fg)">{total}</text>'
    )
    parts.append(
        f'<text x="{cx}" y="{cy + 14}" text-anchor="middle" font-size="10" '
        f'fill="var(--c-muted)" letter-spacing="0.08em">CYCLES</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


def _render_history_strip(cycles: list[sqlite3.Row], n: int = 24) -> str:
    """Recent state strip — newest on the right, n squares."""
    # cycles is newest-first; reverse to render oldest -> newest left to right
    recent = list(cycles[:n])[::-1]
    if not recent:
        return (
            '<div class="history-strip empty">no cycles yet</div>'
        )
    boxes = []
    for c in recent:
        cls = _badge_class(c["state"])
        title = (
            f"#{c['id']} · {c['state']} · {c['timestamp']}"
            + (f" · {c['hit_month']}" if c["hit_month"] else "")
        )
        boxes.append(
            f'<span class="hbox h-{cls}" title="{_esc(title)}"></span>'
        )
    return f'<div class="history-strip">{"".join(boxes)}</div>'


# --- main render -------------------------------------------------------------


def render_dashboard(
    db_path: Path,
    out_path: Path,
    twocaptcha_balance: str | None = None,
    months_checked: list[str] | None = None,
) -> None:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    cycles = conn.execute(
        "SELECT * FROM cycles ORDER BY id DESC LIMIT 100"
    ).fetchall()
    total = conn.execute("SELECT COUNT(*) FROM cycles").fetchone()[0]
    counts = {
        s: conn.execute(
            "SELECT COUNT(*) FROM cycles WHERE state = ?", (s,)
        ).fetchone()[0]
        for s in ("EMPTY", "AVAILABLE", "UNCERTAIN", "ERROR")
    }
    last_avail = conn.execute(
        "SELECT timestamp, hit_month FROM cycles WHERE state = 'AVAILABLE' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    first_cycle = conn.execute(
        "SELECT timestamp FROM cycles ORDER BY id ASC LIMIT 1"
    ).fetchone()
    avg_dur = conn.execute(
        "SELECT AVG(duration_ms) FROM cycles WHERE duration_ms > 0"
    ).fetchone()[0]
    # last 24h cycles for the timeline chart
    now = datetime.now()
    since = (now - timedelta(hours=24)).isoformat(timespec="seconds")
    cycles_24h = conn.execute(
        "SELECT id, timestamp, state, hit_month FROM cycles "
        "WHERE timestamp >= ? ORDER BY id ASC",
        (since,),
    ).fetchall()
    conn.close()

    # --- derived
    has_data = bool(cycles)
    last = cycles[0] if has_data else None
    last_state = last["state"] if last else "WAITING"
    last_time = last["timestamp"] if last else "—"
    last_hit_month = last["hit_month"] if last else None
    last_id = last["id"] if last else None

    if first_cycle:
        try:
            first_dt = datetime.fromisoformat(first_cycle["timestamp"])
            uptime_str = _fmt_uptime(int((now - first_dt).total_seconds()))
        except Exception:
            uptime_str = "—"
    else:
        uptime_str = "—"

    if last_avail:
        last_avail_str = (
            f"{_fmt_ago(last_avail['timestamp'], now)}"
            + (f" · {last_avail['hit_month']}" if last_avail['hit_month'] else "")
        )
    else:
        last_avail_str = "never"

    est_cost_str = f"${total * COST_PER_CYCLE_USD:.2f}"

    try:
        balance_str = (
            f"${float(twocaptcha_balance):.2f}" if twocaptcha_balance else "—"
        )
    except Exception:
        balance_str = twocaptcha_balance or "—"

    if avg_dur:
        avg_dur_str = f"{(avg_dur / 1000.0):.1f}s"
    else:
        avg_dur_str = "—"

    months_str = ", ".join(months_checked) if months_checked else "—"
    consulate_sub = f"{CONSULATE_LABEL} · {APPOINTMENT_TYPE}"
    if months_checked:
        consulate_sub += f" · months: {', '.join(months_checked)}"

    badge_cls = _badge_class(last_state)

    # --- table rows
    debug_dir = out_path.parent / "debug"
    rows = []
    for c in cycles:
        cls = _badge_class(c["state"])
        dur_s = (c["duration_ms"] or 0) / 1000.0
        cycle_img = debug_dir / f"cycle_{c['id']}.png"
        img_cell = (
            f'<a class="row-link" href="debug/cycle_{c["id"]}.png" '
            f'target="_blank">view</a>'
            if cycle_img.exists() else '<span class="muted">—</span>'
        )
        note = (c["note"] or "")
        if len(note) > 140:
            note = note[:140] + "…"
        rows.append(
            "<tr>"
            f"<td class='mono'>#{c['id']}</td>"
            f"<td class='mono nowrap'>{_esc(_fmt_dt(c['timestamp']))}</td>"
            f"<td><span class='badge {cls}'>{_esc(c['state'])}</span></td>"
            f"<td>{_esc(c['hit_month'] or '')}</td>"
            f"<td class='mono'>{dur_s:.1f}s</td>"
            f"<td>{img_cell}</td>"
            f"<td class='note'>{_esc(note)}</td>"
            "</tr>"
        )
    rows_html = "\n".join(rows) if rows else (
        "<tr><td colspan='7' class='empty-cell'>"
        "Waiting for first cycle…</td></tr>"
    )

    # --- hero image
    latest_img = out_path.parent / "dashboard_latest.png"
    if latest_img.exists():
        cache_bust = int(latest_img.stat().st_mtime)
        hero_img_html = (
            f'<div class="hero-shot">'
            f'<img src="dashboard_latest.png?t={cache_bust}" '
            f'alt="latest captured screenshot" loading="lazy"></div>'
        )
    else:
        hero_img_html = (
            '<div class="hero-shot empty">'
            '<div class="hero-shot-placeholder">'
            '<div class="ph-glyph">◔</div>'
            '<div>No screenshot yet</div>'
            '<div class="ph-sub">A capture will appear after the first cycle.</div>'
            '</div></div>'
        )

    # --- charts
    timeline_svg = _render_timeline_24h(cycles_24h, now)
    donut_svg = _render_donut(counts)
    history_strip_html = _render_history_strip(cycles, n=24)

    # --- legend for the timeline / donut
    legend_html = (
        '<div class="legend">'
        '<span><i class="dot d-available"></i>AVAILABLE</span>'
        '<span><i class="dot d-empty"></i>EMPTY</span>'
        '<span><i class="dot d-uncertain"></i>UNCERTAIN</span>'
        '<span><i class="dot d-error"></i>ERROR</span>'
        '</div>'
    )

    hero_meta = []
    if last:
        hero_meta.append(
            f'<div class="hero-meta-item">'
            f'<span class="k">Cycle</span>'
            f'<span class="v mono">#{last_id}</span></div>'
        )
        hero_meta.append(
            f'<div class="hero-meta-item">'
            f'<span class="k">Captured</span>'
            f'<span class="v mono">{_esc(_fmt_dt(last_time))}</span>'
            f'<span class="ago">{_esc(_fmt_ago(last_time, now))}</span></div>'
        )
        if last_hit_month:
            hero_meta.append(
                f'<div class="hero-meta-item">'
                f'<span class="k">Hit month</span>'
                f'<span class="v">{_esc(last_hit_month)}</span></div>'
            )
    hero_meta_html = "".join(hero_meta)

    waiting_banner = ""
    if not has_data:
        waiting_banner = (
            '<div class="banner">Waiting for the first cycle to land. '
            'This page auto-refreshes every 30 seconds.</div>'
        )

    generated_at = now.strftime("%Y-%m-%d %H:%M:%S")

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="refresh" content="30">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(PROJECT_NAME)} · {_esc(CONSULATE_LABEL)}</title>
<style>
:root {{
  --c-bg: #f6f7f9;
  --c-bg-card: #ffffff;
  --c-bg-soft: #f0f2f5;
  --c-fg: #0f172a;
  --c-fg-soft: #334155;
  --c-muted: #64748b;
  --c-border: #e6e8ec;
  --c-border-strong: #d6dae0;
  --c-track: #eef0f3;
  --c-grid: #e3e6eb;
  --c-accent: #3b82f6;
  --c-available: #16a34a;
  --c-empty: #94a3b8;
  --c-uncertain: #f59e0b;
  --c-error: #ef4444;
  --c-booked: #2563eb;
  --shadow-sm: 0 1px 2px rgba(15, 23, 42, 0.04), 0 1px 3px rgba(15, 23, 42, 0.04);
  --shadow-md: 0 4px 12px rgba(15, 23, 42, 0.06);
  --radius: 12px;
  --radius-sm: 8px;
  --radius-xs: 6px;
}}

@media (prefers-color-scheme: dark) {{
  :root {{
    --c-bg: #0b0d12;
    --c-bg-card: #14171d;
    --c-bg-soft: #1a1d24;
    --c-fg: #e6e8ec;
    --c-fg-soft: #c2c7d0;
    --c-muted: #8a93a3;
    --c-border: #232730;
    --c-border-strong: #2c313c;
    --c-track: #1c1f26;
    --c-grid: #242832;
    --c-accent: #60a5fa;
    --c-available: #22c55e;
    --c-empty: #64748b;
    --c-uncertain: #f59e0b;
    --c-error: #f87171;
    --c-booked: #3b82f6;
    --shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.4);
    --shadow-md: 0 4px 16px rgba(0, 0, 0, 0.45);
  }}
}}

* {{ box-sizing: border-box; }}
html, body {{ margin: 0; padding: 0; }}
body {{
  font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI",
    Roboto, Oxygen, Ubuntu, sans-serif;
  background: var(--c-bg);
  color: var(--c-fg);
  -webkit-font-smoothing: antialiased;
  font-size: 14px;
  line-height: 1.5;
}}
.container {{
  max-width: 1240px;
  margin: 0 auto;
  padding: 32px 28px 64px;
}}

/* header */
.app-header {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 28px;
  flex-wrap: wrap;
}}
.brand {{
  display: flex;
  align-items: center;
  gap: 12px;
}}
.brand .logo {{
  width: 36px; height: 36px;
  border-radius: 10px;
  background: linear-gradient(135deg, var(--c-accent), #8b5cf6);
  display: grid; place-items: center;
  color: white; font-weight: 700; font-size: 14px;
  box-shadow: var(--shadow-sm);
}}
.brand h1 {{
  margin: 0; font-size: 18px; font-weight: 600; letter-spacing: -0.01em;
}}
.brand .sub {{
  font-size: 12px; color: var(--c-muted); margin-top: 2px;
}}
.header-status {{
  display: flex; align-items: center; gap: 10px;
  font-size: 12px; color: var(--c-muted);
}}
.live-dot {{
  width: 8px; height: 8px; border-radius: 50%;
  background: var(--c-available);
  box-shadow: 0 0 0 0 rgba(34, 197, 94, 0.6);
  animation: pulse 2s infinite;
}}
@keyframes pulse {{
  0% {{ box-shadow: 0 0 0 0 rgba(34, 197, 94, 0.5); }}
  70% {{ box-shadow: 0 0 0 8px rgba(34, 197, 94, 0); }}
  100% {{ box-shadow: 0 0 0 0 rgba(34, 197, 94, 0); }}
}}

.banner {{
  background: var(--c-bg-card);
  border: 1px dashed var(--c-border-strong);
  color: var(--c-muted);
  border-radius: var(--radius);
  padding: 14px 18px;
  margin-bottom: 20px;
  font-size: 13px;
}}

/* hero */
.hero {{
  background: var(--c-bg-card);
  border: 1px solid var(--c-border);
  border-radius: var(--radius);
  box-shadow: var(--shadow-sm);
  overflow: hidden;
  margin-bottom: 20px;
}}
.hero-top {{
  display: flex;
  flex-wrap: wrap;
  gap: 24px;
  padding: 20px 24px;
  border-bottom: 1px solid var(--c-border);
  align-items: center;
  justify-content: space-between;
}}
.hero-state {{
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}}
.state-pill {{
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 8px 14px;
  border-radius: 999px;
  font-weight: 600;
  font-size: 13px;
  letter-spacing: 0.02em;
  border: 1px solid transparent;
}}
.state-pill .dot {{
  width: 8px; height: 8px; border-radius: 50%;
  background: currentColor;
}}
.state-pill.available {{ background: rgba(22, 163, 74, 0.12); color: var(--c-available); border-color: rgba(22, 163, 74, 0.2); }}
.state-pill.empty     {{ background: rgba(100, 116, 139, 0.12); color: var(--c-fg-soft); border-color: var(--c-border-strong); }}
.state-pill.uncertain {{ background: rgba(245, 158, 11, 0.14); color: var(--c-uncertain); border-color: rgba(245, 158, 11, 0.25); }}
.state-pill.error     {{ background: rgba(239, 68, 68, 0.12); color: var(--c-error); border-color: rgba(239, 68, 68, 0.25); }}
.state-pill.booked    {{ background: rgba(37, 99, 235, 0.12); color: var(--c-booked); border-color: rgba(37, 99, 235, 0.25); }}

.hero-meta {{
  display: flex; gap: 22px; flex-wrap: wrap;
  align-items: baseline;
}}
.hero-meta-item {{ display: flex; flex-direction: column; gap: 2px; }}
.hero-meta-item .k {{
  font-size: 10px; text-transform: uppercase; letter-spacing: 0.08em;
  color: var(--c-muted); font-weight: 600;
}}
.hero-meta-item .v {{ font-size: 14px; color: var(--c-fg); font-weight: 500; }}
.hero-meta-item .ago {{ font-size: 11px; color: var(--c-muted); }}

.hero-shot {{
  background: var(--c-bg-soft);
  display: grid; place-items: center;
  padding: 16px;
}}
.hero-shot img {{
  display: block;
  max-width: 100%;
  max-height: 600px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--c-border);
  background: var(--c-bg-card);
}}
.hero-shot.empty {{
  padding: 64px 24px;
}}
.hero-shot-placeholder {{
  text-align: center; color: var(--c-muted); font-size: 13px;
}}
.hero-shot-placeholder .ph-glyph {{
  font-size: 42px; margin-bottom: 8px; opacity: 0.5;
}}
.hero-shot-placeholder .ph-sub {{
  font-size: 11px; margin-top: 4px;
}}

.hero-history {{
  padding: 14px 24px 18px;
  display: flex;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
  border-top: 1px solid var(--c-border);
  background: var(--c-bg-card);
}}
.hero-history .label {{
  font-size: 10px; text-transform: uppercase; letter-spacing: 0.08em;
  color: var(--c-muted); font-weight: 600;
}}
.history-strip {{
  display: inline-flex; gap: 4px;
}}
.history-strip.empty {{
  color: var(--c-muted); font-size: 12px;
}}
.hbox {{
  display: inline-block;
  width: 18px; height: 18px;
  border-radius: 4px;
  background: var(--c-empty);
  transition: transform 0.15s ease;
}}
.hbox:hover {{ transform: scale(1.15); }}
.h-available {{ background: var(--c-available); }}
.h-empty     {{ background: var(--c-empty); opacity: 0.55; }}
.h-uncertain {{ background: var(--c-uncertain); }}
.h-error     {{ background: var(--c-error); }}
.h-booked    {{ background: var(--c-booked); }}

/* stat grid */
.stats {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 12px;
  margin-bottom: 20px;
}}
.stat {{
  background: var(--c-bg-card);
  border: 1px solid var(--c-border);
  border-radius: var(--radius);
  padding: 14px 16px;
  box-shadow: var(--shadow-sm);
  display: flex; flex-direction: column; gap: 6px;
  min-height: 76px;
}}
.stat .label {{
  font-size: 10px;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--c-muted);
  font-weight: 600;
}}
.stat .value {{
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--c-fg);
  line-height: 1.2;
}}
.stat .value.small {{ font-size: 14px; font-weight: 500; }}
.stat.accent .value {{ color: var(--c-accent); }}
.stat.success .value {{ color: var(--c-available); }}
.stat.warn .value {{ color: var(--c-uncertain); }}
.stat.danger .value {{ color: var(--c-error); }}

/* card */
.card {{
  background: var(--c-bg-card);
  border: 1px solid var(--c-border);
  border-radius: var(--radius);
  box-shadow: var(--shadow-sm);
  padding: 18px 20px;
  margin-bottom: 20px;
}}
.card-head {{
  display: flex; align-items: center; justify-content: space-between;
  gap: 12px; margin-bottom: 12px;
}}
.card-title {{
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.01em;
  color: var(--c-fg);
}}
.card-sub {{
  font-size: 11px; color: var(--c-muted);
}}

.charts-row {{
  display: grid;
  grid-template-columns: 2fr 1fr;
  gap: 16px;
  margin-bottom: 20px;
}}
@media (max-width: 900px) {{
  .charts-row {{ grid-template-columns: 1fr; }}
}}

.chart {{
  display: block;
  width: 100%;
  height: auto;
}}

.donut-card {{
  display: flex;
  flex-direction: column;
  gap: 8px;
}}
.donut-wrap {{
  display: flex; align-items: center; gap: 16px; justify-content: center;
}}
.donut {{
  width: 180px; height: 180px;
  flex-shrink: 0;
}}
.donut-legend {{
  display: flex; flex-direction: column; gap: 6px;
  font-size: 12px;
  min-width: 130px;
}}
.donut-legend .row {{
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
}}
.donut-legend .lhs {{ display: flex; align-items: center; gap: 8px; }}
.donut-legend .lhs i {{
  width: 10px; height: 10px; border-radius: 3px; display: inline-block;
}}
.donut-legend .count {{
  font-variant-numeric: tabular-nums;
  color: var(--c-muted);
  font-weight: 500;
}}

.legend {{
  display: flex; gap: 14px; flex-wrap: wrap;
  font-size: 11px; color: var(--c-muted);
}}
.legend .dot {{
  width: 8px; height: 8px; border-radius: 50%;
  display: inline-block; margin-right: 6px; vertical-align: middle;
}}
.d-available {{ background: var(--c-available); }}
.d-empty     {{ background: var(--c-empty); }}
.d-uncertain {{ background: var(--c-uncertain); }}
.d-error     {{ background: var(--c-error); }}

/* table */
.table-wrap {{
  background: var(--c-bg-card);
  border: 1px solid var(--c-border);
  border-radius: var(--radius);
  box-shadow: var(--shadow-sm);
  overflow: hidden;
}}
.table-wrap .card-head {{
  padding: 16px 20px;
  margin-bottom: 0;
  border-bottom: 1px solid var(--c-border);
}}
.scroll-x {{ overflow-x: auto; }}
table {{
  width: 100%;
  border-collapse: collapse;
}}
th, td {{
  padding: 10px 14px;
  text-align: left;
  border-bottom: 1px solid var(--c-border);
  vertical-align: middle;
}}
th {{
  background: var(--c-bg-soft);
  font-size: 10px;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--c-muted);
  font-weight: 600;
}}
td {{ font-size: 13px; color: var(--c-fg-soft); }}
tbody tr:last-child td {{ border-bottom: none; }}
tbody tr:hover td {{ background: var(--c-bg-soft); }}
.mono {{
  font-family: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  font-size: 12px;
  color: var(--c-fg);
  font-variant-numeric: tabular-nums;
}}
.nowrap {{ white-space: nowrap; }}
.muted {{ color: var(--c-muted); }}
.note {{
  color: var(--c-muted);
  font-size: 12px;
  max-width: 360px;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.row-link {{
  color: var(--c-accent);
  text-decoration: none;
  font-size: 12px;
  font-weight: 500;
}}
.row-link:hover {{ text-decoration: underline; }}
.empty-cell {{
  text-align: center;
  color: var(--c-muted);
  padding: 36px 14px;
  font-size: 13px;
}}

/* badges (table) */
.badge {{
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.02em;
  border: 1px solid transparent;
}}
.badge.empty     {{ background: rgba(100, 116, 139, 0.12); color: var(--c-fg-soft); }}
.badge.available {{ background: rgba(22, 163, 74, 0.14); color: var(--c-available); }}
.badge.uncertain {{ background: rgba(245, 158, 11, 0.16); color: var(--c-uncertain); }}
.badge.error     {{ background: rgba(239, 68, 68, 0.14); color: var(--c-error); }}
.badge.booked    {{ background: rgba(37, 99, 235, 0.14); color: var(--c-booked); }}

footer {{
  margin-top: 28px;
  text-align: center;
  font-size: 11px;
  color: var(--c-muted);
}}
footer .sep {{ margin: 0 8px; opacity: 0.5; }}
</style>
</head>
<body>
<div class="container">

  <header class="app-header">
    <div class="brand">
      <div class="logo">VS</div>
      <div>
        <h1>{_esc(PROJECT_NAME)}</h1>
        <div class="sub">{_esc(consulate_sub)}</div>
      </div>
    </div>
    <div class="header-status">
      <span class="live-dot"></span>
      <span>Live · auto-refresh 30s</span>
    </div>
  </header>

  {waiting_banner}

  <section class="hero">
    <div class="hero-top">
      <div class="hero-state">
        <span class="state-pill {badge_cls}">
          <span class="dot"></span>{_esc(last_state)}
        </span>
        <div class="hero-meta">{hero_meta_html}</div>
      </div>
    </div>
    {hero_img_html}
    <div class="hero-history">
      <span class="label">Recent states</span>
      {history_strip_html}
      <span class="muted" style="font-size:11px;margin-left:auto">oldest → newest</span>
    </div>
  </section>

  <section class="stats">
    <div class="stat accent">
      <span class="label">Total cycles</span>
      <span class="value">{total}</span>
    </div>
    <div class="stat success">
      <span class="label">Available</span>
      <span class="value">{counts['AVAILABLE']}</span>
    </div>
    <div class="stat">
      <span class="label">Empty</span>
      <span class="value">{counts['EMPTY']}</span>
    </div>
    <div class="stat warn">
      <span class="label">Uncertain</span>
      <span class="value">{counts['UNCERTAIN']}</span>
    </div>
    <div class="stat danger">
      <span class="label">Errors</span>
      <span class="value">{counts['ERROR']}</span>
    </div>
    <div class="stat">
      <span class="label">Uptime</span>
      <span class="value">{_esc(uptime_str)}</span>
    </div>
    <div class="stat">
      <span class="label">Last AVAILABLE</span>
      <span class="value small">{_esc(last_avail_str)}</span>
    </div>
    <div class="stat">
      <span class="label">2Captcha balance</span>
      <span class="value">{_esc(balance_str)}</span>
    </div>
    <div class="stat">
      <span class="label">Est. spent</span>
      <span class="value">{est_cost_str}</span>
    </div>
    <div class="stat">
      <span class="label">Avg cycle</span>
      <span class="value">{_esc(avg_dur_str)}</span>
    </div>
  </section>

  <section class="charts-row">
    <div class="card">
      <div class="card-head">
        <div>
          <div class="card-title">Last 24 hours</div>
          <div class="card-sub">{len(cycles_24h)} cycles · each dot is one poll</div>
        </div>
        {legend_html}
      </div>
      {timeline_svg}
    </div>
    <div class="card donut-card">
      <div class="card-head">
        <div>
          <div class="card-title">State distribution</div>
          <div class="card-sub">across all logged cycles</div>
        </div>
      </div>
      <div class="donut-wrap">
        {donut_svg}
        <div class="donut-legend">
          <div class="row"><span class="lhs"><i style="background:var(--c-available)"></i>Available</span><span class="count">{counts['AVAILABLE']}</span></div>
          <div class="row"><span class="lhs"><i style="background:var(--c-empty)"></i>Empty</span><span class="count">{counts['EMPTY']}</span></div>
          <div class="row"><span class="lhs"><i style="background:var(--c-uncertain)"></i>Uncertain</span><span class="count">{counts['UNCERTAIN']}</span></div>
          <div class="row"><span class="lhs"><i style="background:var(--c-error)"></i>Error</span><span class="count">{counts['ERROR']}</span></div>
        </div>
      </div>
    </div>
  </section>

  <section class="table-wrap">
    <div class="card-head">
      <div>
        <div class="card-title">Recent cycles</div>
        <div class="card-sub">last {len(cycles)} · newest first</div>
      </div>
    </div>
    <div class="scroll-x">
      <table>
        <thead>
          <tr>
            <th>#</th><th>Time</th><th>State</th><th>Month</th>
            <th>Duration</th><th>Shot</th><th>Note</th>
          </tr>
        </thead>
        <tbody>
{rows_html}
        </tbody>
      </table>
    </div>
  </section>

  <footer>
    {_esc(PROJECT_NAME)}
    <span class="sep">·</span>
    Generated {_esc(generated_at)}
    <span class="sep">·</span>
    page refreshes every 30s
  </footer>
</div>
</body>
</html>
"""
    out_path.write_text(html, encoding="utf-8")
