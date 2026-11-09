#!/usr/bin/env python3
"""Download Dukascopy 1-minute Nasdaq 100 (USATECHIDXUSD) candles, one UTC day per file, politely.
Usage: fetch_duka.py START_DATE END_DATE OUT_DIR   (dates YYYY-MM-DD; skips Saturdays; resumes)"""
import datetime as dt, os, sys, time, urllib.request, urllib.error
URL = "https://datafeed.dukascopy.com/datafeed/USATECHIDXUSD/%04d/%02d/%02d/BID_candles_min_1.bi5"
start, end, out = dt.date.fromisoformat(sys.argv[1]), dt.date.fromisoformat(sys.argv[2]), sys.argv[3]
os.makedirs(out, exist_ok=True)
d, got, skipped = start, 0, 0
while d <= end:
    path = os.path.join(out, d.isoformat() + ".bi5")
    if d.weekday() == 5 or os.path.exists(path): d += dt.timedelta(days=1); continue
    wait = 2
    for attempt in range(6):
        try:
            with urllib.request.urlopen(URL % (d.year, d.month - 1, d.day), timeout=30) as r: data = r.read()
            with open(path, "wb") as f: f.write(data)
            got += 1; break
        except urllib.error.HTTPError as e:
            if e.code == 404: open(path, "wb").close(); skipped += 1; break
            time.sleep(wait); wait *= 2  # back off when the server asks us to slow down
        except (urllib.error.URLError, OSError):
            time.sleep(wait); wait *= 2
    else:
        print("gave up on", d, flush=True)
    if got % 50 == 0 and got: print("downloaded", got, "days, up to", d, flush=True)
    time.sleep(1.5)
    d += dt.timedelta(days=1)
print("done: downloaded %d, empty %d" % (got, skipped), flush=True)
