#!/usr/bin/env python3
"""Transport Desk trial downloads for the daily Cuberoot download email (Willy, 1 Jan 2027).

Real download counts of the public trial files on GitHub Releases (tags td-trial-*), which GitHub keeps per file.
"Since last report" compares with the counts saved by the previous daily run (file TD_PREV_FILE, kept in the
workflow's cache). This section never blocks the main report: on any error it says so in one line.
"""
from __future__ import annotations
import html, json, os, sys, urllib.request
from pathlib import Path

REPO = "willyros01/Cuberoot"
TD_LABELS = (("Windows", "Windows"), ("Mac-Universal", "Mac universal"), ("Linux-AMD64", "Linux AMD64"),
             ("Linux-ARM64", "Linux ARM64"))
DOCS = "Guides and manuals"


def _fetch(url):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "cuberoot-daily"})
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def counts(fetch=_fetch):
    totals = {label: 0 for _, label in TD_LABELS}
    totals[DOCS] = 0
    for page in range(1, 6):
        releases = fetch(f"https://api.github.com/repos/{REPO}/releases?per_page=100&page={page}")
        if not releases:
            break
        for rel in releases:
            if not str(rel.get("tag_name", "")).startswith("td-trial-"):
                continue
            for a in rel.get("assets", []):
                name, n = str(a.get("name", "")), a.get("download_count")
                if type(n) is not int or n < 0:
                    raise ValueError("Invalid download count")
                for key, label in TD_LABELS:
                    if name.endswith("-" + key + ".zip"):
                        totals[label] += n
                        break
                else:
                    if name.lower().endswith(".pdf"):
                        totals[DOCS] += n
    return totals


def section(totals, previous):
    lines = ["", "TRANSPORT DESK TRIAL DOWNLOADS (GitHub release files)",
             f"{'PACKAGE':<27} {'SINCE LAST REPORT':>17} {'LIFETIME':>11}"]
    rows = []
    for label, life in totals.items():
        prev = previous.get(label) if isinstance(previous, dict) else None
        since = (life - prev) if type(prev) is int and 0 <= prev <= life else None
        rows.append((label, since, life))
        shown = "-" if since is None else f"{since:,}"
        lines.append(f"{label:<27} {shown:>17} {life:>11,}")
    lines.append("Completed file downloads recorded by GitHub (robots can be included).")
    return "\n".join(lines) + "\n", rows


def html_table(rows):
    if not rows:
        return ""
    cell = 'style="padding:13px 8px;border-bottom:1px solid #d8dfe8"'
    trs = "".join(
        f'<tr style="background:{"#f3f6fa" if i % 2 else "#ffffff"}"><td {cell}>{html.escape(label)}</td>'
        f'<td align="right" {cell}>{"-" if since is None else f"{since:,}"}</td>'
        f'<td align="right" {cell}>{life:,}</td></tr>' for i, (label, since, life) in enumerate(rows))
    return ('<h2 style="font-size:23px;margin:28px 0 10px">Transport Desk trial downloads</h2>'
            '<table role="table" width="100%" cellpadding="0" cellspacing="0" style="width:100%;border-collapse:collapse;table-layout:fixed;font-size:18px">'
            '<thead><tr style="background:#183452;color:#fff;font-size:16px"><th align="left" style="width:45%;padding:12px 8px">Package</th>'
            '<th align="right" style="width:27%;padding:12px 5px">Since last</th><th align="right" style="width:28%;padding:12px 8px">Lifetime</th></tr></thead>'
            '<tbody>' + trs + '</tbody></table>'
            '<p style="font-size:15px;color:#687384;margin:6px 0 0">Completed file downloads recorded by GitHub (robots can be included).</p>')


def block(fetch=_fetch):
    """(text, html) for the email; saves today's counts for tomorrow. Never raises."""
    path = os.environ.get("TD_PREV_FILE", "").strip()
    try:
        previous = json.loads(Path(path).read_text()) if path and Path(path).is_file() else {}
    except Exception:
        previous = {}
    try:
        totals = counts(fetch)
        text, rows = section(totals, previous)
        if path:
            Path(path).write_text(json.dumps(totals))
        return text, html_table(rows)
    except Exception as exc:
        return "\nTransport Desk trial downloads: not available today (" + type(exc).__name__ + ").\n", ""


def selftest():
    import tempfile
    fake = lambda: [[{"tag_name": "td-trial-0.5.7.8", "assets": [
        {"name": "TD-Trial-0.5.7.8-Windows.zip", "download_count": 7},
        {"name": "TD-Trial-0.5.7.8-Mac-Universal.zip", "download_count": 3},
        {"name": "TD-Trial-0.5.7.8-Linux-AMD64.zip", "download_count": 2},
        {"name": "TD-Trial-0.5.7.8-Linux-ARM64.zip", "download_count": 1},
        {"name": "TD-Trial-Guide-Windows-0.5.7.8.pdf", "download_count": 4},
        {"name": "SHA256SUMS.txt", "download_count": 9}]},
        {"tag_name": "ate-1.0", "assets": [{"name": "x-Windows.zip", "download_count": 50}]}], []]
    pages = fake()
    totals = counts(lambda url: pages.pop(0))
    assert totals == {"Windows": 7, "Mac universal": 3, "Linux AMD64": 2, "Linux ARM64": 1, DOCS: 4}, totals
    text, rows = section(totals, {"Windows": 5, "Mac universal": 3})
    assert "TRANSPORT DESK TRIAL DOWNLOADS" in text
    assert rows[0] == ("Windows", 2, 7) and rows[1] == ("Mac universal", 0, 3) and rows[2][1] is None
    assert "Transport Desk trial downloads" in html_table(rows) and html_table([]) == ""
    _, rows = section(totals, {"Windows": 99})          # saved count above today's: no negative "since"
    assert rows[0][1] is None
    try:
        counts(lambda url: [{"tag_name": "td-trial-x", "assets": [{"name": "a-Windows.zip", "download_count": -1}]}])
    except ValueError:
        pass
    else:
        raise AssertionError("Negative count accepted")
    with tempfile.TemporaryDirectory() as d:
        os.environ["TD_PREV_FILE"] = os.path.join(d, "prev.json")
        pages = fake(); t, h = block(lambda url: pages.pop(0))       # first day: no "since" yet, counts saved
        assert "TRANSPORT DESK" in t and json.loads(Path(os.environ["TD_PREV_FILE"]).read_text())["Windows"] == 7
        pages = fake(); t, h = block(lambda url: pages.pop(0))       # next day: since = 0
        assert "Windows" in t and "<h2" in h
        def boom(url): raise OSError("offline")
        t, h = block(boom)
        assert "not available today" in t and h == ""
        os.environ.pop("TD_PREV_FILE")
    print("PASS: Transport Desk trial downloads (grouping, since-last, no negatives, saved counts, offline)")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        selftest()
    else:
        t, _ = block()
        print(t)
