#!/usr/bin/env python3
"""Cuberoot site check: daily email (Willy, 4 Dec 2026).

Sent by the same daily run as the 9:17 am emails (same cron-job.org start, same
Resend key), as its own email. Read only: it changes nothing on the site.

ALERT when any of these is not as it should be:
  1. The app links file (.well-known/apple-app-site-association) names only
     Willy's own apps, under his Apple developer ID.
  2. The Android links file (.well-known/assetlinks.json) names only his own
     apps, with their known signing fingerprints.
  3. The site's address file (CNAME) still says www.cuberoot-systems.com.
  4. The main branch is still locked (no deleting, no history rewrites).
Also lists every change in the last day to the sensitive files (the links
files, CNAME, the app download files, workflows, admin, cockpit, vault keys),
with who made it and its description, so anything unexpected stands out.
"""
from __future__ import annotations

import datetime as dt
import html
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import urllib.request

ROOT = Path(__file__).resolve().parent.parent.parent
SOURCE = ROOT / "build" / "apk-counter" / "resend-daily.py"
spec = importlib.util.spec_from_file_location("cuberoot_resend_daily", SOURCE)
daily = importlib.util.module_from_spec(spec)
spec.loader.exec_module(daily)

FROM_EMAIL = "Cuberoot Site Check <onboarding@resend.dev>"
TEAM = "VXMLKHF72B"
IOS_APPS = {"io.github.willyros01.scorecard", "io.github.willyros01.fidunio", "io.github.willyros01.marker"}
ANDROID = {
    "io.github.willyros01.scorecard": {"40:74:4E:50:63:93:2D:E6:68:31:71:7A:EB:3D:EE:A6:47:E6:81:D9:6E:11:F7:C9:64:34:C3:0C:DF:EF:53:86"},
    "io.github.willyros01.marker": {"0F:0D:A0:69:F2:C8:B2:84:2B:EB:4D:24:24:15:D7:00:69:A6:BB:31:37:FC:90:A7:5E:6D:16:19:AD:32:DE:FF"},
}
SENSITIVE = [".well-known", "CNAME", "downloads", "console/Console.ipa", "console/manifest.plist",
             ".github/workflows", "admin", "cockpit", "vault/admin.json", "vault/readers.json", "build"]


def check_apple(text):
    problems = []
    try:
        d = json.loads(text)
        for det in d["applinks"]["details"]:
            for app_id in det.get("appIDs", []):
                team, _, bundle = app_id.partition(".")
                if team != TEAM: problems.append(f"Apple links file names another developer: {app_id}")
                elif bundle not in IOS_APPS: problems.append(f"Apple links file names an unknown app: {app_id}")
    except Exception as e:
        problems.append(f"Apple links file cannot be read ({type(e).__name__})")
    return problems


def check_android(text):
    problems = []
    try:
        for entry in json.loads(text):
            t = entry.get("target", {})
            name = t.get("package_name", "?")
            if name not in ANDROID: problems.append(f"Android links file names an unknown app: {name}"); continue
            extra = set(t.get("sha256_cert_fingerprints", [])) - ANDROID[name]
            if extra: problems.append(f"Android links file has an unknown signing fingerprint for {name}")
    except Exception as e:
        problems.append(f"Android links file cannot be read ({type(e).__name__})")
    return problems


def check_cname(text):
    return [] if text.strip() == "www.cuberoot-systems.com" else [f"Site address file (CNAME) says: {text.strip()[:80]}"]


def branch_locked(token, opener=urllib.request.urlopen):
    req = urllib.request.Request("https://api.github.com/repos/willyros01/Cuberoot/branches/main",
        headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json", "User-Agent": "Cuberoot-Site-Check/1.0"})
    with opener(req, timeout=30) as r:
        return bool(json.loads(r.read(200000)).get("protected"))


def recent_changes(since_iso):
    out = subprocess.run(["git", "-C", str(ROOT), "log", f"--since={since_iso}", "--name-only",
                          "--format=@@%h|%an|%ad|%s", "--date=iso", "--", *SENSITIVE],
                         capture_output=True, text=True, check=True).stdout
    changes, cur = [], None
    for line in out.splitlines():
        if line.startswith("@@"):
            h, who, when, what = line[2:].split("|", 3)
            cur = {"commit": h, "who": who, "when": when[:16], "what": what, "files": []}
            changes.append(cur)
        elif line.strip() and cur:
            cur["files"].append(line.strip())
    return changes


def build(problems, locked, changes, date):
    status = "ALERT" if problems or not locked else "OK"
    lines = [f"Cuberoot site check {date}: {status}", ""]
    if not locked: problems = problems + ["The main branch is NOT locked (deleting and history rewrites are allowed)."]
    lines += ["Problems:"] + ([f"- {p}" for p in problems] or ["- None. Links files, site address and branch lock are as they should be."])
    lines += ["", "Changes to sensitive files in the last day:"]
    if not changes: lines.append("- None.")
    for c in changes:
        lines.append(f"- {c['when']} {c['who']}: {c['what']}")
        lines += [f"    {f}" for f in c["files"][:12]]
        if len(c["files"]) > 12: lines.append(f"    … and {len(c['files']) - 12} more files")
    text = "\n".join(lines) + "\n"
    colour = "#b42318" if status == "ALERT" else "#1f7a3a"
    ps = "".join(f"<li>{html.escape(p)}</li>" for p in problems) or "<li>None. Links files, site address and branch lock are as they should be.</li>"
    cs = "".join(f"<li><b>{html.escape(c['when'])}</b> {html.escape(c['who'])}: {html.escape(c['what'])}<br>"
                 f"<span style='color:#3d4756'>{html.escape(', '.join(c['files'][:12]))}{' …' if len(c['files']) > 12 else ''}</span></li>" for c in changes) or "<li>None.</li>"
    page = (f"<html><body style='font-family:-apple-system,Segoe UI,Arial,sans-serif;font-size:19px;line-height:1.45;color:#111'><main style='max-width:720px'>"
            f"<h1 style='font-size:28px;margin:0 0 10px'>Cuberoot site check {html.escape(date)}: <span style='color:{colour}'>{status}</span></h1>"
            f"<h2 style='font-size:22px'>Problems</h2><ul>{ps}</ul><h2 style='font-size:22px'>Changes to sensitive files in the last day</h2><ul>{cs}</ul></main></body></html>")
    return status, text, page


def main():
    key = os.environ.get("CUBEROOT_RESEND_API_KEY", "").strip()
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not key.startswith("re_"): raise ValueError("Missing or invalid CUBEROOT_RESEND_API_KEY GitHub secret")
    now = dt.datetime.now(dt.timezone.utc)
    date = now.astimezone(daily.counts.TZ).date().isoformat()
    try:
        problems = (check_apple((ROOT / ".well-known/apple-app-site-association").read_text())
                    + check_android((ROOT / ".well-known/assetlinks.json").read_text())
                    + check_cname((ROOT / "CNAME").read_text()))
        locked = branch_locked(token)
        changes = recent_changes((now - dt.timedelta(hours=25)).isoformat())
        status, text, page = build(problems, locked, changes, date)
    except Exception as exc:
        accepted = daily.send_email(key, "Cuberoot site check FAILURE - " + date,
            "The site check could not run for " + date + " (" + type(exc).__name__ + "). Review GitHub Actions.", "site-check-failure-" + date)
        print("Failure message accepted by Resend ID=" + accepted)
        raise RuntimeError("Site check could not run") from None
    old = daily.FROM_EMAIL
    daily.FROM_EMAIL = FROM_EMAIL
    try:
        accepted = daily.send_email(key, f"Cuberoot site check - {date}: {status}", text, f"site-check-v1-{date}-{status}", html_body=page)
    finally:
        daily.FROM_EMAIL = old
    print(f"PASS: {status}; Resend accepted {date} email ID={accepted}")


def selftest():
    good_apple = (ROOT / ".well-known/apple-app-site-association").read_text()
    assert check_apple(good_apple) == [], check_apple(good_apple)
    bad = json.loads(good_apple); bad["applinks"]["details"].append({"appIDs": ["ABCDE12345.com.evil.app"], "components": []})
    assert any("another developer" in p for p in check_apple(json.dumps(bad)))
    bad2 = json.loads(good_apple); bad2["applinks"]["details"][0]["appIDs"].append(TEAM + ".io.github.willyros01.other")
    assert any("unknown app" in p for p in check_apple(json.dumps(bad2)))
    good_android = (ROOT / ".well-known/assetlinks.json").read_text()
    assert check_android(good_android) == []
    ba = json.loads(good_android); ba[0]["target"]["sha256_cert_fingerprints"].append("AA:BB")
    assert any("fingerprint" in p for p in check_android(json.dumps(ba)))
    assert check_cname("www.cuberoot-systems.com\n") == [] and check_cname("evil.example")
    s, t, p = build([], True, [], "2026-12-05"); assert s == "OK" and "None." in t
    s, t, p = build([], False, [{"commit": "a", "who": "x", "when": "2026-12-05 09:00", "what": "<b>y</b>", "files": ["CNAME"]}], "2026-12-05")
    assert s == "ALERT" and "NOT locked" in t and "&lt;b&gt;" in p and "<b>y</b>" not in p
    print("PASS: site check (self-test)")


if __name__ == "__main__":
    import sys
    selftest() if "--self-test" in sys.argv else main()
