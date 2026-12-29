#!/usr/bin/env python3
"""Tracks how the view counts of all 40C3 talks on media.ccc.de develop.

Runs on the Pi from cron every 15 minutes, installed as ~/bin/ccc-views.py:

  ccc-views.py fetch            save the current view counts (does nothing after END)
  ccc-views.py report [N]       top N talks with their growth (default 20)
  ccc-views.py talk WORDS       hourly history of the talks whose title matches
  ccc-views.py csv              everything as CSV: time,slug,title,views

Only changed counts are stored, to spare the SD card.
"""
import csv
import gzip
import json
import os
import signal
import sqlite3
import sys
import time
import urllib.request
from datetime import datetime

URL = "https://api.media.ccc.de/public/conferences/40c3"
END = datetime(2027, 1, 6).astimezone().timestamp()
DB = os.path.expanduser("~/ccc-views/views.db")
HOUR = 3600


def connect():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    db = sqlite3.connect(DB, timeout=30)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS talk(guid TEXT PRIMARY KEY, slug TEXT, title TEXT, lang TEXT);
        CREATE TABLE IF NOT EXISTS run(time INTEGER PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS views(guid TEXT, time INTEGER, views INTEGER,
                                         PRIMARY KEY(guid, time)) WITHOUT ROWID;
    """)
    return db


def fetch(db):
    now = int(time.time())
    if now >= END:
        return
    request = urllib.request.Request(URL, headers={"Accept-Encoding": "gzip", "User-Agent": "ccc-views.py"})
    with urllib.request.urlopen(request, timeout=60) as response:
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    events = json.loads(body)["events"]
    last = {guid: views for guid, views, _ in db.execute("SELECT guid, views, max(time) FROM views GROUP BY guid")}
    changed = [(e["guid"], now, e["view_count"]) for e in events if last.get(e["guid"]) != e["view_count"]]
    with db:
        db.execute("INSERT INTO run VALUES(?)", (now,))
        db.executemany("INSERT INTO views VALUES(?,?,?)", changed)
        db.executemany(
            "INSERT INTO talk VALUES(?,?,?,?) ON CONFLICT(guid) DO UPDATE SET"
            " slug=excluded.slug, title=excluded.title, lang=excluded.lang"
            " WHERE (slug, title, lang) IS NOT (excluded.slug, excluded.title, excluded.lang)",
            [(e["guid"], e["slug"], e["title"], e["original_language"]) for e in events])
    print(f"{len(events)} talks, {len(changed)} changed")


def history(db, guid):
    return db.execute("SELECT time, views FROM views WHERE guid=? ORDER BY time", (guid,)).fetchall()


def at(points, when):
    """Views at a point in time, or the first known count if it was not tracked yet."""
    value = points[0][1]
    for t, views in points:
        if t > when:
            break
        value = views
    return value


def spark(points, start, end, width=24):
    """Views gained per time slice, as a small bar chart."""
    edges = [at(points, start + (end - start) * i / width) for i in range(width + 1)]
    gains = [max(0, b - a) for a, b in zip(edges, edges[1:])]
    top = max(gains) or 1
    return "".join("▁▂▃▄▅▆▇█"[round(g / top * 7)] for g in gains)


def when(t):
    return datetime.fromtimestamp(t).strftime("%a %d %b %H:%M")


def report(db, count):
    start, end, runs = db.execute("SELECT min(time), max(time), count(*) FROM run").fetchone()
    if not runs:
        sys.exit("no data yet")
    rows = []
    for guid, title, lang in db.execute("SELECT guid, title, lang FROM talk").fetchall():
        points = history(db, guid)
        rows.append((points[-1][1], at(points, end - 24 * HOUR), points[0][1], spark(points, start, end), lang, title))
    now_rank = sorted(rows, key=lambda r: -r[0])
    day_rank = {id(r): i for i, r in enumerate(sorted(rows, key=lambda r: -r[1]), 1)}
    print(f"{when(start)} to {when(end)}, {runs} runs, {len(rows)} talks\n")
    print(f"{'#':>3} {'24h':>4} {'views':>7} {'+24h':>6} {'+all':>6}  {'views gained over time':24}  title")
    for i, r in enumerate(now_rank[:count], 1):
        moved = day_rank[id(r)] - i
        print(f"{i:3} {f'{moved:+}' if moved else '=':>4} {r[0]:7} {r[0] - r[1]:+6} {r[0] - r[2]:+6}  {r[3]}  {r[5]} [{r[4]}]")


def talk(db, words):
    end = db.execute("SELECT max(time) FROM run").fetchone()[0]
    found = db.execute("SELECT guid, title FROM talk WHERE title LIKE ? ORDER BY title", (f"%{words}%",)).fetchall()
    if not found:
        sys.exit(f"no talk matches: {words}")
    for guid, title in found:
        points = history(db, guid)
        print(f"\n{title}")
        t, before = points[0]
        print(f"  {when(t)} {before:7}")
        while t < end:
            t = min(t + HOUR, end)
            now = at(points, t)
            print(f"  {when(t)} {now:7} {now - before:+6}")
            before = now


def export(db):
    out = csv.writer(sys.stdout)
    out.writerow(["time", "slug", "title", "views"])
    for t, *rest in db.execute("SELECT time, slug, title, views FROM views JOIN talk USING(guid) ORDER BY time, slug"):
        out.writerow([datetime.fromtimestamp(t).isoformat(), *rest])


def main():
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # end quietly in "csv | head"
    command, args = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    if command == "fetch":
        fetch(connect())
    elif command == "report":
        report(connect(), int(args[0]) if args else 20)
    elif command == "talk" and args:
        talk(connect(), " ".join(args))
    elif command == "csv":
        export(connect())
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
