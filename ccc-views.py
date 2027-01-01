#!/usr/bin/env python3
"""Tracks how the view counts of all Chaos Communication Congress and Camp talks on media.ccc.de develop.

Runs on the Pi from cron every 15 minutes, installed as ~/bin/ccc-views.py:

  ccc-views.py fetch              save the view counts of every congress that is due
  ccc-views.py report [CONF] [N]  top N talks with their growth (default: newest congress, 20)
  ccc-views.py talk WORDS         history of the talks whose title matches, at most one line per hour
  ccc-views.py csv                everything as CSV: time,conference,slug,title,views

The older a congress, the less often it is checked, see INTERVALS. New ones are picked up by themselves.
Only changed counts are stored, to spare the SD card.

Sends a Pushover message when a congress had no successful check for a day.
"""
import csv
import gzip
import json
import os
import re
import signal
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime

URL = "https://api.media.ccc.de/public/conferences"
CONGRESS = re.compile(r"\d+c3|rc3(-\d+)?|camp\d{4}")  # camps too, but not the side events like 37c3-meta
DB = os.path.expanduser("~/ccc-views/views.db")
PUSHOVER = os.path.expanduser("~/.config/pushover.env")  # PUSHOVER_TOKEN=... and PUSHOVER_USER=...
HOUR = 3600
DAY = 24 * HOUR
# (time since the last talk, time between checks)
INTERVALS = [(14 * DAY, HOUR // 4), (60 * DAY, HOUR), (180 * DAY, 6 * HOUR)]
SLACK = 5 * 60  # cron doesn't start on the exact second
STALE = DAY + HOUR  # the extra hour gives the daily checks a few retries before the alert


def connect():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    db = sqlite3.connect(DB, timeout=30)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS conference(acronym TEXT PRIMARY KEY, title TEXT, last_talk INTEGER, listed INTEGER);
        CREATE TABLE IF NOT EXISTS talk(guid TEXT PRIMARY KEY, conference TEXT, slug TEXT, title TEXT, lang TEXT);
        CREATE TABLE IF NOT EXISTS run(conference TEXT, time INTEGER, PRIMARY KEY(conference, time)) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS views(guid TEXT, time INTEGER, views INTEGER,
                                         PRIMARY KEY(guid, time)) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS alerted(name TEXT PRIMARY KEY);
    """)
    return db


def get(url):
    request = urllib.request.Request(url, headers={"Accept-Encoding": "gzip", "User-Agent": "ccc-views.py"})
    with urllib.request.urlopen(request, timeout=60) as response:
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    return json.loads(body)


def interval(last_talk, now):
    """Time between checks of a congress."""
    if last_talk is None:  # announced, but no talks yet
        return HOUR
    return next((pause for age, pause in INTERVALS if now - last_talk <= age), DAY)


def due(last, pause, now):
    return last is None or now - last >= pause - SLACK


def fetch_list(db, now):
    """Look for new ones: daily, hourly in August (camp) and December (congress) when they show up."""
    listed = db.execute("SELECT max(listed) FROM conference").fetchone()[0]
    if not due(listed, HOUR if time.localtime(now).tm_mon in (8, 12) else DAY, now):
        return
    found = [(c["acronym"], c["title"], now) for c in get(URL)["conferences"] if CONGRESS.fullmatch(c["acronym"])]
    with db:
        db.executemany(
            "INSERT INTO conference(acronym, title, listed) VALUES(?,?,?) ON CONFLICT(acronym) DO UPDATE SET"
            " title=excluded.title, listed=excluded.listed", found)


def fetch_conference(db, acronym, now):
    events = get(f"{URL}/{acronym}")["events"]
    changed = []
    for e in events:
        last = db.execute("SELECT views FROM views WHERE guid=? ORDER BY time DESC LIMIT 1", (e["guid"],)).fetchone()
        if last is None or last[0] != e["view_count"]:
            changed.append((e["guid"], now, e["view_count"]))
    dates = [e["date"] or e["release_date"] for e in events]  # the camp1999 talks have no date
    last_talk = max((int(datetime.fromisoformat(d).timestamp()) for d in dates if d), default=None)
    with db:
        db.execute("INSERT INTO run VALUES(?,?)", (acronym, now))
        db.execute("UPDATE conference SET last_talk=? WHERE acronym=?", (last_talk, acronym))
        db.executemany("INSERT INTO views VALUES(?,?,?)", changed)
        db.executemany(
            "INSERT INTO talk VALUES(?,?,?,?,?) ON CONFLICT(guid) DO UPDATE SET"
            " conference=excluded.conference, slug=excluded.slug, title=excluded.title, lang=excluded.lang"
            " WHERE (conference, slug, title, lang)"
            " IS NOT (excluded.conference, excluded.slug, excluded.title, excluded.lang)",
            [(e["guid"], acronym, e["slug"], e["title"], e["original_language"]) for e in events])
    print(f"{acronym}: {len(events)} talks, {len(changed)} changed")


def push(title, message):
    with open(PUSHOVER) as f:
        env = dict(line.strip().split("=", 1) for line in f if "=" in line)
    data = {"token": env["PUSHOVER_TOKEN"], "user": env["PUSHOVER_USER"], "title": title, "message": message}
    with urllib.request.urlopen("https://api.pushover.net/1/messages.json",
                                urllib.parse.urlencode(data).encode(), timeout=30):
        pass


def alert(db, now):
    """One message per outage: a name is only reported again after it has recovered."""
    checks = db.execute(
        "SELECT acronym, (SELECT max(time) FROM run WHERE conference=acronym) FROM conference"
        " UNION ALL SELECT 'list of congresses', max(listed) FROM conference").fetchall()
    stale = {name: last for name, last in checks if last is None or now - last > STALE}
    alerted = {name for name, in db.execute("SELECT name FROM alerted")}
    new = [name for name in stale if name not in alerted]
    if new:
        lines = [f"{name}: {when(stale[name]) if stale[name] else 'never'}" for name in new]
        push("ccc-views failed", "\n".join(["Last successful check (journalctl -t ccc-views):", *lines]))
    if stale.keys() != alerted:
        with db:
            db.execute("DELETE FROM alerted")
            db.executemany("INSERT INTO alerted VALUES(?)", [(name,) for name in stale])


def fetch(db):
    """One failing request must not cost the other congresses their data."""
    now = int(time.time())
    failed = False

    def attempt(name, what, *args):
        nonlocal failed
        try:
            what(db, *args)
        except Exception as e:  # anything: a changed API must still get as far as the alert
            print(f"{name}: {e!r}", file=sys.stderr)
            failed = True

    attempt("list", fetch_list, now)
    for acronym, last_talk, last in db.execute(
            "SELECT acronym, last_talk, (SELECT max(time) FROM run WHERE conference=acronym)"
            " FROM conference ORDER BY last_talk DESC").fetchall():
        if due(last, interval(last_talk, now), now):
            attempt(acronym, fetch_conference, acronym, now)
    attempt("alert", alert, now)
    if failed:
        sys.exit(1)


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
    return datetime.fromtimestamp(t).strftime("%a %d %b %Y %H:%M")


def report(db, conference, count):
    if conference is None:
        newest = db.execute("SELECT acronym FROM conference ORDER BY last_talk DESC LIMIT 1").fetchone()
        conference = newest[0] if newest else ""
    start, end, runs = db.execute(
        "SELECT min(time), max(time), count(*) FROM run WHERE conference=?", (conference,)).fetchone()
    if not runs:
        sys.exit(f"no data yet: {conference}")
    rows = []
    for guid, title, lang in db.execute(
            "SELECT guid, title, lang FROM talk WHERE conference=?", (conference,)).fetchall():
        points = history(db, guid)
        rows.append((points[-1][1], at(points, end - DAY), points[0][1], spark(points, start, end), lang, title))
    now_rank = sorted(rows, key=lambda r: -r[0])
    day_rank = {id(r): i for i, r in enumerate(sorted(rows, key=lambda r: -r[1]), 1)}
    print(f"{conference}: {when(start)} to {when(end)}, {runs} runs, {len(rows)} talks\n")
    print(f"{'#':>3} {'24h':>4} {'views':>7} {'+24h':>6} {'+all':>6}  {'views gained over time':24}  title")
    for i, r in enumerate(now_rank[:count], 1):
        moved = day_rank[id(r)] - i
        print(f"{i:3} {f'{moved:+}' if moved else '=':>4} {r[0]:7} {r[0] - r[1]:+6} {r[0] - r[2]:+6}  {r[3]}  {r[5]} [{r[4]}]")


def talk(db, words):
    found = db.execute(
        "SELECT guid, conference, title, (SELECT max(time) FROM run WHERE run.conference=talk.conference)"
        " FROM talk WHERE title LIKE ? ORDER BY title", (f"%{words}%",)).fetchall()
    if not found:
        sys.exit(f"no talk matches: {words}")
    for guid, conference, title, end in found:
        points = history(db, guid)
        print(f"\n{title} [{conference}]")
        t, before = points[0]
        print(f"  {when(t)} {before:7}")
        while t < end:
            t = min(t + HOUR, end)
            now = at(points, t)
            if now != before:
                print(f"  {when(t)} {now:7} {now - before:+6}")
            before = now


def export(db):
    out = csv.writer(sys.stdout)
    out.writerow(["time", "conference", "slug", "title", "views"])
    for t, *rest in db.execute(
            "SELECT time, conference, slug, title, views FROM views JOIN talk USING(guid) ORDER BY time, slug"):
        out.writerow([datetime.fromtimestamp(t).isoformat(), *rest])


def main():
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # end quietly in "csv | head"
    command, args = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    if command == "fetch":
        fetch(connect())
    elif command == "report":
        conference = args.pop(0).lower() if args and not args[0].isdigit() else None
        report(connect(), conference, int(args[0]) if args else 20)
    elif command == "talk" and args:
        talk(connect(), " ".join(args))
    elif command == "csv":
        export(connect())
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
