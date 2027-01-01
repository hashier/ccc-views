# ccc-views

Tracks how the view counts of all Chaos Communication Congress and Camp talks on [media.ccc.de](https://media.ccc.de) develop: every congress with recordings since 17C3, including both rC3s, and every camp since 1999. New ones are picked up by themselves. "Congress" below means camps too.

Stdlib Python only. Data: the public media.ccc.de API. It only knows the current counts, so the history starts when tracking did: 29 Dec 2026 for 40C3, 31 Dec 2026 for the older congresses, 1 Jan 2027 for the camps. The counts don't include YouTube.

The older a congress, the less often it is checked:

| Time since its last talk | Checked every |
|---|---|
| up to 2 weeks | 15 minutes |
| up to 60 days | hour |
| up to 180 days | 6 hours |
| longer | day |

Only changed counts are stored, to spare the SD card. The `run` table has the time of every check, so a missing row means "unchanged" and not "not checked".

## Usage

```sh
ccc-views.py fetch           # save the view counts of every congress that is due
ccc-views.py report          # top 20 of the newest congress: growth, rank changes over 24 hours, mini chart
ccc-views.py report 32c3 50  # top 50 of another one
ccc-views.py talk frag8      # history of the talks whose title matches
ccc-views.py csv             # everything as CSV: time,conference,slug,title,views
```

The data is in `~/ccc-views/views.db` (SQLite).

## Deploy (Pi)

```sh
scp -p ccc-views.py pi:bin/
```

Crontab, off the full quarter hour because that is when everyone else's jobs run:

```
7,22,37,52 * * * * /home/chl/bin/ccc-views.py fetch 2>&1 | logger -t ccc-views
```

Cron always starts it every 15 minutes, `fetch` decides what is due. Logs: `journalctl -t ccc-views`.

When a congress, or the list of congresses, had no successful check for a day (25 hours, so the daily checks get a few retries), `fetch` sends one Pushover message per outage. It reads `PUSHOVER_TOKEN=` and `PUSHOVER_USER=` from `~/.config/pushover.env`. It can't report that the Pi itself is down.
