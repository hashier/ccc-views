# ccc-views

Tracks how the view counts of all [40C3](https://media.ccc.de/c/40c3) talks on media.ccc.de develop over the first week.

Stdlib Python only. Data: the public media.ccc.de API, one request every 15 minutes. Only changed counts are stored, to spare the SD card. The counts don't include YouTube.

## Usage

```sh
ccc-views.py fetch       # save the current view counts
ccc-views.py report      # top 20: growth, rank changes over 24 hours, mini chart
ccc-views.py talk frag8  # hourly history of the talks whose title matches
ccc-views.py csv         # everything as CSV: time,slug,title,views
```

The data is in `~/ccc-views/views.db` (SQLite). To track another congress, change `URL` and `END` at the top of the script, and use a new `DB`.

## Deploy (Pi)

```sh
scp -p ccc-views.py pi:bin/
```

Crontab, off the full quarter hour because that is when everyone else's jobs run:

```
7,22,37,52 * * * * /home/chl/bin/ccc-views.py fetch 2>&1 | logger -t ccc-views
```

`fetch` does nothing after `END`, so the line can stay until someone removes it. Logs: `journalctl -t ccc-views`.
