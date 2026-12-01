#!/usr/bin/env python3
"""The Marker: daily usage email (Willy, 1 Dec 2026).

Sent by the same daily run as the download-click email (same cron-job.org
start, same Resend key, same 09:17-to-09:17 Toronto reporting day), as its
own email. The figures come from The Marker's helper on Cloudflare
(GET /usage-stats): counts only, no golfers' names.

What is counted:
  - Round setups: each time someone opens "Choose a course" in The Marker;
    a guest once a Toronto day, a signed-in golfer up to twice, 3+ hours
    apart. Counted from 1 Dec 2026 on.
  - Cards posted to The Scorecard (members' rounds); a re-posted card once.
  - Golf courses used: from posted cards, and courses picked in a search
    (guest rounds included). A course picked from the saved list or the
    phone's recent courses is known only once its card is posted.
"""
from __future__ import annotations

import datetime as dt
import html
import importlib.util
import json
import os
from pathlib import Path
import sys
import urllib.request

SOURCE = Path(__file__).resolve().parent.parent / "apk-counter" / "resend-daily.py"
spec = importlib.util.spec_from_file_location("cuberoot_resend_daily", SOURCE)
daily = importlib.util.module_from_spec(spec)
spec.loader.exec_module(daily)

HELPER = "https://marker.willyros01.workers.dev/usage-stats"
FROM_EMAIL = "The Marker Usage Report <onboarding@resend.dev>"


def fetch_stats(start, end, opener=urllib.request.urlopen):
    url = f"{HELPER}?from={int(start.timestamp() * 1000)}&to={int(end.timestamp() * 1000)}"
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Cuberoot-Marker-Reporter/1.0"})
    with opener(req, timeout=40) as r:
        data = json.loads(r.read(200000))
    check(data)
    return data


def check(d):
    """Refuse anything incomplete or inconsistent: no figure is ever invented."""
    for part in ("period", "lifetime"):
        p = d.get(part)
        if not isinstance(p, dict):
            raise ValueError("Missing " + part)
        for k in ("setups", "signedIn", "guests", "cardsPosted"):
            v = p.get(k)
            if type(v) is not int or v < 0:
                raise ValueError(f"Bad {part}.{k}")
        if p["signedIn"] + p["guests"] != p["setups"]:
            raise ValueError(part + ": signed in + guests does not equal setups")
    if d["period"]["setups"] > d["lifetime"]["setups"]:
        raise ValueError("Period setups above lifetime")
    if not isinstance(d.get("courses"), list):
        raise ValueError("Missing courses")
    for c in d["courses"]:
        if not isinstance(c.get("name"), str) or type(c.get("cardsPosted")) is not int or type(c.get("searchedPicks")) is not int:
            raise ValueError("Bad course entry")


def build(d, day):
    p, l = d["period"], d["lifetime"]
    rows = [
        ("Round setups", p["setups"], l["setups"]),
        ("  signed in", p["signedIn"], l["signedIn"]),
        ("  guests", p["guests"], l["guests"]),
        ("Cards posted", p["cardsPosted"], l["cardsPosted"]),
    ]
    text = ["THE MARKER USAGE", "Reporting date: " + day + " (America/Toronto)",
            "Period: yesterday 9:17 AM to today 9:17 AM Toronto", "",
            f"{'':<16} {'PERIOD':>8} {'LIFETIME':>9}"]
    text += [f"{n:<16} {a:>8,} {b:>9,}" for n, a, b in rows]
    text += ["", "GOLF COURSES USED (period)"]
    if d["courses"]:
        text += [f"{c['name']}: {c['cardsPosted']} posted, {c['searchedPicks']} searched" for c in d["courses"]]
    else:
        text += ["None known."]
    text += ["", "Round setups: each time someone opens Choose a course; a guest once a day, a signed-in golfer",
             "up to twice a day, 3+ hours apart;",
             "counted from " + d.get("setupsCountedSince", "2026-12-01") + ". Cards posted: members' cards sent to The Scorecard.",
             "Courses: from posted cards and searches only; a course picked from the saved",
             "list shows only once its card is posted."]
    trs = "".join(
        f'<tr style="background:{"#ffffff" if i % 2 == 0 else "#f3f6fa"};font-weight:{"700" if not n.startswith(" ") else "500"}">'
        f'<td style="padding:15px 8px;border-bottom:1px solid #d8dfe8">{html.escape(n.strip().capitalize() if n.startswith(" ") else n)}</td>'
        f'<td align="right" style="padding:15px 8px;border-bottom:1px solid #d8dfe8">{a:,}</td>'
        f'<td align="right" style="padding:15px 8px;border-bottom:1px solid #d8dfe8">{b:,}</td></tr>'
        for i, (n, a, b) in enumerate(rows))
    ctrs = "".join(
        f'<tr><td style="padding:12px 8px;border-bottom:1px solid #d8dfe8">{html.escape(c["name"])}</td>'
        f'<td align="right" style="padding:12px 8px;border-bottom:1px solid #d8dfe8">{c["cardsPosted"]}</td>'
        f'<td align="right" style="padding:12px 8px;border-bottom:1px solid #d8dfe8">{c["searchedPicks"]}</td></tr>'
        for c in d["courses"]) or '<tr><td colspan="3" style="padding:12px 8px">None known.</td></tr>'
    th = 'style="padding:14px 8px"'
    page = (
        '<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"></head>'
        '<body style="margin:0;padding:16px 10px;background:#fff;color:#17212f;font-family:Arial,Helvetica,sans-serif;-webkit-text-size-adjust:100%;text-size-adjust:100%">'
        '<main style="max-width:680px;margin:auto">'
        '<h1 style="font-size:28px;line-height:1.2;margin:8px 0 12px">The Marker Usage</h1>'
        f'<p style="font-size:21px;margin:0 0 12px;font-weight:bold">{html.escape(day)} · Toronto</p>'
        '<p style="font-size:18px;line-height:1.5;margin:0 0 20px">Reporting period: yesterday 9:17 AM to today 9:17 AM Toronto time.</p>'
        '<table width="100%" cellpadding="0" cellspacing="0" style="width:100%;border-collapse:collapse;font-size:19px;line-height:1.3">'
        f'<thead><tr style="background:#183452;color:#fff;font-size:16px"><th align="left" {th}>Rounds</th><th align="right" {th}>Period</th><th align="right" {th}>Lifetime</th></tr></thead>'
        f'<tbody>{trs}</tbody></table>'
        '<h2 style="font-size:24px;margin:28px 0 10px">Golf courses used</h2>'
        '<table width="100%" cellpadding="0" cellspacing="0" style="width:100%;border-collapse:collapse;font-size:19px;line-height:1.3">'
        f'<thead><tr style="background:#183452;color:#fff;font-size:16px"><th align="left" {th}>Course</th><th align="right" {th}>Posted</th><th align="right" {th}>Searched</th></tr></thead>'
        f'<tbody>{ctrs}</tbody></table>'
        '<p style="font-size:17px;line-height:1.45;color:#3d4756;margin:16px 0 0">Round setups: each time someone opens Choose a course; a guest once a day, a signed-in golfer up to twice a day, 3+ hours apart; '
        f'counted from {html.escape(d.get("setupsCountedSince", "2026-12-01"))}. Cards posted: members\' cards sent to The Scorecard.</p>'
        '<p style="font-size:17px;line-height:1.45;color:#3d4756;margin:8px 0 0">Courses come from posted cards and searches only. '
        'A course picked from the saved list shows only once its card is posted.</p>'
        '</main></body></html>')
    return "\n".join(text) + "\n", page


def main():
    key = os.environ.get("CUBEROOT_RESEND_API_KEY", "").strip()
    if not key.startswith("re_"):
        raise ValueError("Missing or invalid CUBEROOT_RESEND_API_KEY GitHub secret")
    now = dt.datetime.now(dt.timezone.utc)
    if now.astimezone(daily.counts.TZ).time() < dt.time(9, 17):
        raise RuntimeError("Too early: the report needs at least 09:17 Toronto time")
    day, start, end, _ = daily.current_day_window(now)
    date = day.isoformat()
    try:
        text, page = build(fetch_stats(start, end), date)
    except Exception as exc:
        accepted = daily.send_email(key, "The Marker usage report FAILURE - " + date,
            "The Marker's usage figures could not be read or checked for " + date +
            " (" + type(exc).__name__ + "). No figures were invented. Review GitHub Actions.",
            "marker-usage-failure-" + date)
        print("Failure message accepted by Resend ID=" + accepted)
        raise RuntimeError("Usage report could not be created") from None
    old = daily.FROM_EMAIL
    daily.FROM_EMAIL = FROM_EMAIL
    try:
        accepted = daily.send_email(key, "The Marker Usage - " + date, text, "marker-usage-v1-" + date, html_body=page)
    finally:
        daily.FROM_EMAIL = old
    print("PASS: Resend accepted " + date + " email ID=" + accepted)


def selftest():
    good = {"period": {"setups": 3, "signedIn": 1, "guests": 2, "cardsPosted": 2},
            "lifetime": {"setups": 4, "signedIn": 2, "guests": 2, "cardsPosted": 9},
            "courses": [{"name": "Cedar Brook G&C <Club>", "cardsPosted": 1, "searchedPicks": 1}],
            "setupsCountedSince": "2026-12-01"}
    check(good)
    text, page = build(good, "2026-12-02")
    assert "Round setups" in text and "Cedar Brook G&C <Club>: 1 posted, 1 searched" in text
    assert "Cedar Brook G&amp;C &lt;Club&gt;" in page and "<Club>" not in page
    assert "Signed in" in page and "Guests" in page and "The Marker Usage" in page
    _, empty = build({**good, "courses": []}, "2026-12-02")
    assert "None known." in empty
    for bad in ({**good, "period": {**good["period"], "guests": 5}},
                {**good, "lifetime": {**good["lifetime"], "setups": 1, "signedIn": 0, "guests": 1}},
                {k: v for k, v in good.items() if k != "courses"},
                {**good, "period": {**good["period"], "cardsPosted": -1}}):
        try: check(bad)
        except ValueError: pass
        else: raise AssertionError("Bad figures accepted")

    class R:
        def __init__(self, b): self.b = b
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, *a): return self.b
    seen = {}
    def opener(req, timeout):
        seen["url"] = req.full_url
        return R(json.dumps(good).encode())
    s = dt.datetime(2026, 12, 1, 14, 17, tzinfo=dt.timezone.utc)
    e = dt.datetime(2026, 12, 2, 14, 17, tzinfo=dt.timezone.utc)
    assert fetch_stats(s, e, opener) == good
    assert seen["url"] == HELPER + "?from=1796134620000&to=1796221020000"
    print("PASS: Marker usage report checks, empty and bad figures, escaping, period address")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        selftest()
    else:
        try: main()
        except Exception as exc:
            print("FAILED: " + type(exc).__name__ + ": " + str(exc)[:200], file=sys.stderr)
            sys.exit(1)
