#!/usr/bin/env python3
"""Google Cloud daily usage email (Willy, 2 Dec 2026).

Sent by the same daily run as the download-click and The Marker emails (same
cron-job.org start, same Resend key), as its own email.

Reads ONLY Google's usage counters (Cloud Monitoring), through a read-only
identity that GitHub gets for this run (no key stored anywhere). It can read
no data, messages or keys and change nothing. Set up once with cgu.txt.

For every Google project that identity may read, for yesterday (Toronto day)
and the month so far:
  - each server function: times it ran, paid running hours
    (Cloud Run Functions / Cloud Run: billed instance time;
     older 1st-generation functions: total running time)
  - database (Firestore): reads, writes, deletes, against Google's free daily amounts
A WARNING line shows when a project's functions used more than 1 paid hour in
a day, or the database went over 80% of a free daily amount.
Hours, not dollars: dollars need Google's billing export (a paid add-on).
"""
from __future__ import annotations

import datetime as dt
import html
import importlib.util
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request

SOURCE = Path(__file__).resolve().parent.parent / "apk-counter" / "resend-daily.py"
spec = importlib.util.spec_from_file_location("cuberoot_resend_daily", SOURCE)
daily = importlib.util.module_from_spec(spec)
spec.loader.exec_module(daily)

FROM_EMAIL = "Google Cloud Usage Report <onboarding@resend.dev>"
TZ = daily.counts.TZ
FREE = {"reads": 50000, "writes": 20000, "deletes": 20000}   # Firestore free amounts per day
FN_HOURS_WARN = 1.0
FREE_HOURS = 50   # about: 180,000 free processor-seconds a month, shared by all projects (1 processor per function)
MON = "https://monitoring.googleapis.com/v3/projects/{p}/timeSeries?"
PROJECTS = "https://cloudresourcemanager.googleapis.com/v1/projects?pageSize=200"


def call(token, url, opener=urllib.request.urlopen):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token, "User-Agent": "Cuberoot-Cloud-Usage/1.0"})
    with opener(req, timeout=60) as r:
        return json.loads(r.read(5_000_000) or b"{}")


def list_projects(token, opener=urllib.request.urlopen):
    out, tok = [], None
    while True:
        d = call(token, PROJECTS + (("&pageToken=" + urllib.parse.quote(tok)) if tok else ""), opener)
        for p in d.get("projects", []):
            if p.get("lifecycleState") == "ACTIVE":
                out.append((p["projectId"], p.get("name") or p["projectId"]))
        tok = d.get("nextPageToken")
        if not tok:
            return sorted(out, key=lambda x: x[1].lower())


def ends_after(point, start):
    """True when a point's period ends after `start` (a point ending on it belongs to the period before)."""
    try:
        e = dt.datetime.strptime(point["interval"]["endTime"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc)
    except (KeyError, ValueError, TypeError):
        return True   # no end time given: keep it, as before
    s = start if start.tzinfo else start.replace(tzinfo=dt.timezone.utc)
    return e > s + dt.timedelta(seconds=1)


def series(token, project, metric, resource, group, start, end, opener=urllib.request.urlopen):
    """Sum of a DELTA metric per group label over [start, end) (one bucket)."""
    q = {"filter": f'metric.type="{metric}" AND resource.type="{resource}"',
         "interval.startTime": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
         "interval.endTime": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
         "aggregation.alignmentPeriod": f"{int((end - start).total_seconds())}s",
         "aggregation.perSeriesAligner": "ALIGN_DELTA" if group == "dist" else "ALIGN_SUM",
         "pageSize": "1000"}
    if group != "dist":
        q["aggregation.crossSeriesReducer"] = "REDUCE_SUM"
        q["aggregation.groupByFields"] = group
    out, tok = {}, None
    while True:
        if tok:
            q["pageToken"] = tok
        d = call(token, MON.format(p=project) + urllib.parse.urlencode(q), opener)
        for s in d.get("timeSeries", []):
            labels = {**s.get("resource", {}).get("labels", {}), **s.get("metric", {}).get("labels", {})}
            name = labels.get("service_name") or labels.get("function_name") or "database"
            for p in s.get("points", []):
                # Google can also send the period just before the one asked for (ending on our
                # start): never ours (3 Dec 2026: Nov 30 was counted in December).
                if not ends_after(p, start):
                    continue
                v = p["value"]
                if "distributionValue" in v:   # 1st-gen running time: count x mean (nanoseconds)
                    dv = v["distributionValue"]
                    x = int(dv.get("count", 0)) * float(dv.get("mean", 0)) / 1e9
                else:
                    x = float(v.get("doubleValue", v.get("int64Value", 0)))
                out[name] = out.get(name, 0.0) + x
        tok = d.get("nextPageToken")
        if not tok:
            return out


def usage(token, project, start, end, opener=urllib.request.urlopen):
    g = lambda *a: series(token, project, *a, start, end, opener)
    runs = g("run.googleapis.com/request_count", "cloud_run_revision", "resource.label.service_name")
    paid = g("run.googleapis.com/container/billable_instance_time", "cloud_run_revision", "resource.label.service_name")
    runs1 = g("cloudfunctions.googleapis.com/function/execution_count", "cloud_function", "resource.label.function_name")
    time1 = series(token, project, "cloudfunctions.googleapis.com/function/execution_times", "cloud_function", "dist", start, end, opener)
    fns = {}
    for n in set(runs) | set(paid):
        fns[n] = {"runs": int(round(runs.get(n, 0))), "hours": paid.get(n, 0.0) / 3600}
    for n in set(runs1) | set(time1):
        # A 2nd-generation function reports under BOTH counters (Cloud Run name in lower
        # case, function name in mixed case): count it once, from Cloud Run's billed time.
        if n.lower() in fns:
            continue
        f = fns.setdefault(n, {"runs": 0, "hours": 0.0, "gen1": True})
        f["runs"] += int(round(runs1.get(n, 0)))
        f["hours"] += time1.get(n, 0.0) / 3600
    db = {}
    for k, m in (("reads", "read_count"), ("writes", "write_count"), ("deletes", "delete_count")):
        db[k] = int(round(sum(g("firestore.googleapis.com/document/" + m, "firestore_instance", "resource.label.project_id").values())))
    return {"functions": fns, "db": db}


def per_day(token, project, start, end, gen1, opener=urllib.request.urlopen):
    """Paid hours per Toronto day in [start, end): {"2026-12-01": hours}. Same counting
    as usage(): Cloud Run billed time, plus 1st-gen-only functions' running time."""
    out = {}
    def add(metric, resource, aligner, keep=None):
        q = {"filter": f'metric.type="{metric}" AND resource.type="{resource}"',
             "interval.startTime": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "interval.endTime": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
             "aggregation.alignmentPeriod": "86400s", "aggregation.perSeriesAligner": aligner, "pageSize": "1000"}
        tok = None
        while True:
            if tok:
                q["pageToken"] = tok
            d = call(token, MON.format(p=project) + urllib.parse.urlencode(q), opener)
            for sr in d.get("timeSeries", []):
                if keep is not None and sr.get("resource", {}).get("labels", {}).get("function_name") not in keep:
                    continue
                for pt in sr.get("points", []):
                    if not ends_after(pt, start):
                        continue   # the day before the month (see series())
                    e = dt.datetime.strptime(pt["interval"]["endTime"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc)
                    day = (e.astimezone(TZ) - dt.timedelta(hours=12)).date().isoformat()
                    v = pt["value"]
                    if "distributionValue" in v:
                        x = int(v["distributionValue"].get("count", 0)) * float(v["distributionValue"].get("mean", 0)) / 1e9
                    else:
                        x = float(v.get("doubleValue", v.get("int64Value", 0)))
                    out[day] = out.get(day, 0.0) + x / 3600
            tok = d.get("nextPageToken")
            if not tok:
                return
    add("run.googleapis.com/container/billable_instance_time", "cloud_run_revision", "ALIGN_SUM")
    if gen1:
        add("cloudfunctions.googleapis.com/function/execution_times", "cloud_function", "ALIGN_DELTA", set(gen1))
    return out


def check(u):
    for n, f in u["functions"].items():
        if type(f["runs"]) is not int or f["runs"] < 0 or not (f["hours"] >= 0):
            raise ValueError("Bad figure for " + n)
    for k in FREE:
        if type(u["db"].get(k)) is not int or u["db"][k] < 0:
            raise ValueError("Bad database figure " + k)


def warnings(name, day):
    w = []
    h = sum(f["hours"] for f in day["functions"].values())
    if h > FN_HOURS_WARN:
        top = max(day["functions"].items(), key=lambda kv: kv[1]["hours"])[0]
        w.append(f"{name}: functions used {h:.1f} paid hours yesterday (most: {top})")
    for k, lim in FREE.items():
        if day["db"][k] > 0.8 * lim:
            w.append(f"{name}: database {k} {day['db'][k]:,} yesterday (free: {lim:,} a day)")
    return w


def windows(now):
    local = now.astimezone(TZ)
    today = local.replace(hour=0, minute=0, second=0, microsecond=0)
    yday = today - dt.timedelta(days=1)
    month = yday.replace(day=1)
    u = lambda t: t.astimezone(dt.timezone.utc)
    return yday.date(), (u(yday), u(today)), (u(month), u(today))


def build(rows, day):
    """rows: [(project name, yesterday usage or None, month usage or None, error text)]"""
    warn = []
    for name, y, m, err in rows:
        if y:
            warn += warnings(name, y)
    total = sum(f["hours"] for _, _, m, err in rows if m and not err for f in m["functions"].values())
    pct = 100 * total / FREE_HOURS
    tline = f"Month so far, all projects: {total:.2f} paid hours of about {FREE_HOURS} free ({pct:.0f}%)"
    if pct >= 80:
        warn.append(f"All projects: {total:.1f} of about {FREE_HOURS} free paid hours used this month ({pct:.0f}%)")
    text = ["GOOGLE CLOUD DAILY USAGE", f"Day: {day} (Toronto, midnight to midnight)", "Month so far: from the 1st to the end of that day", "", tline, ""]
    text += ["WARNINGS:"] + ["  " + w for w in warn] if warn else ["No warnings."]
    days = {}
    for _, _, m, err in rows:
        for d, h in ((m or {}).get("days") or {}).items():
            days[d] = days.get(d, 0.0) + h
    dlist = sorted(days.items())
    if dlist:
        text += ["", "PAID HOURS PER DAY THIS MONTH (all projects)"] + [f"  {dt.date.fromisoformat(d).strftime('%b %d')}: {h:6.2f} hours" for d, h in dlist]
    for name, y, m, err in rows:
        text += ["", name]
        if err:
            text.append("  could not be read: " + err)
            continue
        fh, fm = sum(f["hours"] for f in y["functions"].values()), sum(f["hours"] for f in m["functions"].values())
        text.append(f"  Functions paid hours: {fh:.2f} yesterday | {fm:.2f} month so far")
        for n in sorted(m["functions"], key=lambda n: -m["functions"][n]["hours"]):
            a, b = y["functions"].get(n, {"runs": 0, "hours": 0.0}), m["functions"][n]
            if b["runs"] or b["hours"] >= 0.005:
                text.append(f"    {n}: {a['runs']:,} runs, {a['hours']:.2f} h yesterday | {b['runs']:,} runs, {b['hours']:.2f} h month")
        text.append("  Database yesterday: " + ", ".join(f"{k} {y['db'][k]:,} of {FREE[k]:,} free" for k in FREE))
    text += ["", "Hours, not dollars: Google's billing page shows the dollars.",
             "Read-only: this report only reads Google's usage counters."]

    td = 'style="padding:10px 6px;border-bottom:1px solid #d8dfe8"'
    tdr = 'align="right" style="padding:10px 6px;border-bottom:1px solid #d8dfe8"'
    th = 'style="padding:12px 6px"'
    parts = []
    for name, y, m, err in rows:
        parts.append(f'<h2 style="font-size:24px;margin:28px 0 8px">{html.escape(name)}</h2>')
        if err:
            parts.append(f'<p style="font-size:19px;color:#a3261b">Could not be read: {html.escape(err)}</p>')
            continue
        fh, fm = sum(f["hours"] for f in y["functions"].values()), sum(f["hours"] for f in m["functions"].values())
        parts.append(f'<p style="font-size:20px;margin:0 0 10px"><b>Functions paid hours:</b> {fh:.2f} yesterday · {fm:.2f} month so far</p>')
        trs = ""
        for i, n in enumerate(sorted(m["functions"], key=lambda n: -m["functions"][n]["hours"])):
            a, b = y["functions"].get(n, {"runs": 0, "hours": 0.0}), m["functions"][n]
            if not (b["runs"] or b["hours"] >= 0.005):
                continue
            trs += (f'<tr style="background:{"#fff" if i % 2 == 0 else "#f3f6fa"}"><td {td}>{html.escape(n)}</td>'
                    f'<td {tdr}>{a["runs"]:,}</td><td {tdr}>{a["hours"]:.2f}</td><td {tdr}>{b["hours"]:.2f}</td></tr>')
        if trs:
            parts.append('<table width="100%" cellpadding="0" cellspacing="0" style="width:100%;border-collapse:collapse;font-size:17px;line-height:1.3">'
                         f'<thead><tr style="background:#183452;color:#fff;font-size:15px"><th align="left" {th}>Function</th><th align="right" {th}>Runs yday</th>'
                         f'<th align="right" {th}>Hours yday</th><th align="right" {th}>Hours month</th></tr></thead><tbody>{trs}</tbody></table>')
        else:
            parts.append('<p style="font-size:19px;margin:0">No server functions ran this month.</p>')
        parts.append('<p style="font-size:19px;margin:12px 0 0"><b>Database yesterday:</b> ' +
                     " · ".join(f"{k} {y['db'][k]:,} of {FREE[k]:,} free" for k in FREE) + "</p>")
    dhtml = ""
    if dlist:
        drows = "".join(f'<tr style="background:{"#fff" if i % 2 == 0 else "#f3f6fa"}"><td {td}>{dt.date.fromisoformat(d).strftime("%b %d")}</td><td {tdr}>{h:.2f}</td></tr>'
                        for i, (d, h) in enumerate(dlist))
        dhtml = ('<h2 style="font-size:24px;margin:28px 0 8px">Paid hours per day this month</h2>'
                 '<p style="font-size:18px;margin:0 0 8px">All projects together.</p>'
                 '<table width="100%" cellpadding="0" cellspacing="0" style="width:100%;border-collapse:collapse;font-size:19px;line-height:1.3">'
                 f'<thead><tr style="background:#183452;color:#fff;font-size:16px"><th align="left" {th}>Day</th><th align="right" {th}>Paid hours</th></tr></thead><tbody>{drows}</tbody></table>')
    wl = ("".join(f'<li style="margin:6px 0">{html.escape(w)}</li>' for w in warn))
    whtml = (f'<div style="background:#fdecea;border:2px solid #a3261b;padding:12px 14px;font-size:20px"><b>WARNINGS</b><ul style="margin:8px 0 0;padding-left:22px">{wl}</ul></div>'
             if warn else '<p style="font-size:21px;font-weight:bold;color:#1d6b35">No warnings.</p>')
    page = ('<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"></head>'
            '<body style="margin:0;padding:16px 10px;background:#fff;color:#17212f;font-family:Arial,Helvetica,sans-serif;-webkit-text-size-adjust:100%;text-size-adjust:100%">'
            '<main style="max-width:680px;margin:auto">'
            '<h1 style="font-size:28px;line-height:1.2;margin:8px 0 12px">Google Cloud Daily Usage</h1>'
            f'<p style="font-size:21px;margin:0 0 12px;font-weight:bold">{html.escape(day)} · Toronto</p>'
            '<p style="font-size:18px;line-height:1.5;margin:0 0 16px">Yesterday, midnight to midnight Toronto time, and the month so far.</p>'
            + f'<div style="background:#eef4fb;border:2px solid #183452;padding:12px 14px;font-size:21px;margin:0 0 16px"><b>{html.escape(tline)}</b></div>'
            + whtml + dhtml + "".join(parts) +
            '<p style="font-size:17px;line-height:1.45;color:#3d4756;margin:24px 0 0">Hours, not dollars: Google\'s billing page shows the dollars. '
            'Read-only: this report only reads Google\'s usage counters.</p></main></body></html>')
    return "\n".join(text) + "\n", page, warn


def collect(token, now, opener=urllib.request.urlopen):
    day, (ys, ye), (ms, me) = windows(now)
    rows = []
    for pid, name in list_projects(token, opener):
        label = name if name == pid else f"{name} ({pid})"
        try:
            y, m = usage(token, pid, ys, ye, opener), usage(token, pid, ms, me, opener)
            check(y); check(m)
            m["days"] = per_day(token, pid, ms, me, [n for n, f in m["functions"].items() if f.get("gen1")], opener)
            rows.append((label, y, m, ""))
        except urllib.error.HTTPError as e:
            rows.append((label, None, None, f"Google refused the read (HTTP {e.code})"))
    if not rows:
        raise ValueError("No Google projects can be read: run cgu.txt")
    return day.isoformat(), rows


def main():
    key = os.environ.get("CUBEROOT_RESEND_API_KEY", "").strip()
    token = os.environ.get("GCP_ACCESS_TOKEN", "").strip()
    if not key.startswith("re_"):
        raise ValueError("Missing or invalid CUBEROOT_RESEND_API_KEY GitHub secret")
    now = dt.datetime.now(dt.timezone.utc)
    day = windows(now)[0].isoformat()
    try:
        if not token:
            raise ValueError("No Google read-only access for this run")
        day, rows = collect(token, now)
        text, page, warn = build(rows, day)
    except Exception as exc:
        accepted = daily.send_email(key, "Google Cloud usage report FAILURE - " + day,
            "Google Cloud usage figures could not be read for " + day + " (" + type(exc).__name__ + ": " +
            str(exc)[:160] + "). No figures were invented. Review GitHub Actions.", "cloud-usage-failure-" + day)
        print("Failure message accepted by Resend ID=" + accepted)
        raise RuntimeError("Usage report could not be created") from None
    old = daily.FROM_EMAIL
    daily.FROM_EMAIL = FROM_EMAIL
    try:
        subject = ("WARNING - " if warn else "") + "Google Cloud Daily Usage - " + day
        idem = "cloud-usage-v1-" + day + ("-" + os.environ.get("GITHUB_RUN_ID", "") if os.environ.get("CLOUD_USAGE_TEST") else "")
        accepted = daily.send_email(key, subject, text, idem, html_body=page)
    finally:
        daily.FROM_EMAIL = old
    print("PASS: Resend accepted " + day + " email ID=" + accepted)


def selftest():
    # 3 Dec 2026: a point whose period ends on our start belongs to the period before (Nov 30 in December)
    st = dt.datetime(2026, 12, 1, 5, 0, tzinfo=dt.timezone.utc)
    assert not ends_after({"interval": {"endTime": "2026-12-01T05:00:00Z"}}, st)
    assert ends_after({"interval": {"endTime": "2026-12-02T05:00:00Z"}}, st)
    assert ends_after({"value": {}}, st)
    class R:
        def __init__(self, b): self.b = b
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, *a): return self.b
    asked = []
    def opener(req, timeout):
        u = req.full_url
        asked.append(u)
        assert req.headers["Authorization"] == "Bearer tok"
        if u.startswith(PROJECTS):
            return R(json.dumps({"projects": [{"projectId": "fidunio-fef13", "name": "FIDUNIO", "lifecycleState": "ACTIVE"},
                                              {"projectId": "gone", "name": "Old", "lifecycleState": "DELETE_REQUESTED"},
                                              {"projectId": "locked", "name": "Locked", "lifecycleState": "ACTIVE"}]}).encode())
        if "/projects/locked/" in u:
            raise urllib.error.HTTPError(u, 403, "denied", {}, None)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(u).query)
        f = q["filter"][0]
        endt = q["interval.endTime"][0]
        month = int(q["aggregation.alignmentPeriod"][0][:-1]) > 86400
        k = 3 if month else 1
        st = dt.datetime.strptime(q["interval.startTime"][0], "%Y-%m-%dT%H:%M:%SZ")
        en = dt.datetime.strptime(endt, "%Y-%m-%dT%H:%M:%SZ")
        if not month and (en - st).days > 1:   # the per-day query of the month: 3 days with use (Dec 02-04)
            ends = [(en - dt.timedelta(days=i)).strftime("%Y-%m-%dT%H:%M:%SZ") for i in (2, 1, 0)]
            def many(ts):
                return [{**x, "points": [{**x["points"][0], "interval": {"endTime": e}} for e in ends]} for x in ts]
        else:
            many = lambda ts: ts
        if "billable_instance_time" in f:
            ts = [{"resource": {"labels": {"service_name": "helpalertsweepv1"}}, "points": [{"interval": {"endTime": endt}, "value": {"doubleValue": 43560.0 * k}}]}]
        elif "request_count" in f:
            ts = [{"resource": {"labels": {"service_name": "helpalertsweepv1"}}, "points": [{"interval": {"endTime": endt}, "value": {"int64Value": str(1440 * k)}}]}]
        elif "execution_count" in f:
            ts = [{"resource": {"labels": {"function_name": "oldFn"}}, "points": [{"interval": {"endTime": endt}, "value": {"int64Value": "10"}}]},
                  {"resource": {"labels": {"function_name": "helpAlertSweepV1"}}, "points": [{"interval": {"endTime": endt}, "value": {"int64Value": str(1440 * k)}}]}]
        elif "execution_times" in f:
            ts = [{"resource": {"labels": {"function_name": "oldFn"}}, "points": [{"interval": {"endTime": endt}, "value": {"distributionValue": {"count": "10", "mean": 2e9}}}]},
                  {"resource": {"labels": {"function_name": "helpAlertSweepV1"}}, "points": [{"interval": {"endTime": endt}, "value": {"distributionValue": {"count": "1440", "mean": 30e9}}}]}]
        elif "read_count" in f:
            ts = [{"resource": {"labels": {"project_id": "fidunio-fef13"}}, "points": [{"interval": {"endTime": endt}, "value": {"int64Value": str(45000 * k)}}]}]
        else:
            ts = []
        return R(json.dumps({"timeSeries": many(ts)}).encode())
    now = dt.datetime(2026, 12, 5, 15, 0, tzinfo=dt.timezone.utc)
    day, (ys, ye), (ms, me) = windows(now)
    assert day.isoformat() == "2026-12-04" and ys == dt.datetime(2026, 12, 4, 5, tzinfo=dt.timezone.utc) and ye == dt.datetime(2026, 12, 5, 5, tzinfo=dt.timezone.utc)
    assert ms == dt.datetime(2026, 12, 1, 5, tzinfo=dt.timezone.utc)
    d, rows = collect("tok", now, opener)
    assert d == "2026-12-04" and [r[0] for r in rows] == ["FIDUNIO (fidunio-fef13)", "Locked (locked)"]
    y = rows[0][1]
    assert y["functions"]["helpalertsweepv1"] == {"runs": 1440, "hours": 12.1}
    assert abs(y["functions"]["oldFn"]["hours"] - 20 / 3600) < 1e-9 and y["db"]["reads"] == 45000
    assert "helpAlertSweepV1" not in y["functions"] and len(y["functions"]) == 2, "2nd-gen function counted twice"
    text, page, warn = build(rows, d)
    assert len(warn) == 2 and "12.1 paid hours" in warn[0] and "helpalertsweepv1" in warn[0] and "reads 45,000" in warn[1]
    assert "could not be read: Google refused the read (HTTP 403)" in text and "WARNINGS" in page
    assert "12.11 yesterday | 36.31 month so far" in text and "1,440 runs, 12.10 h yesterday | 4,320 runs, 36.30 h month" in text
    quiet = [("X", {"functions": {}, "db": {"reads": 1, "writes": 0, "deletes": 0}}, {"functions": {}, "db": {"reads": 1, "writes": 0, "deletes": 0}}, "")]
    t2, p2, w2 = build(quiet, d)
    assert not w2 and "No warnings." in t2 and "all projects: 0.00 paid hours" in t2 and "No server functions ran this month." in p2
    assert "<script" not in page
    assert "PAID HOURS PER DAY THIS MONTH (all projects)" in text and "Dec 02:  12.11 hours" in text and "Dec 04:  12.11 hours" in text and "Dec 01" not in text and "Paid hours per day this month" in page, "daily table"
    assert "Month so far, all projects: 36.31 paid hours of about 50 free (73%)" in text and "of about 50 free" in page, "month total"
    try:
        check({"functions": {"a": {"runs": -1, "hours": 0}}, "db": {"reads": 0, "writes": 0, "deletes": 0}})
    except ValueError: pass
    else: raise AssertionError("bad figure accepted")
    print("PASS: Google Cloud usage report — days, projects, functions (both kinds), database, warnings, unreadable project")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        selftest()
    else:
        try: main()
        except Exception as exc:
            print("FAILED: " + type(exc).__name__ + ": " + str(exc)[:200], file=sys.stderr)
            sys.exit(1)
