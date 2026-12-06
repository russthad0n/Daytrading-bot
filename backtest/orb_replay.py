#!/usr/bin/env python3
"""Replay the bot's opening-range breakout rules over Yahoo 5-minute bars (last ~60 days).
Rules mirrored from bot.py: 15-min range (9:30-9:45), entry on the first 5-min bar that CLOSES above the range
high between 9:45 and 11:00 (bought at that close), stop = range midpoint, target = 2R, flat at 15:50,
strongest-volume breakouts first, max 3 trades a day, sized with the CFG limits. If one bar touches both
stop and target, it counts as a stop (conservative). Usage: orb_replay.py [budget max_loss max_order]"""
import json, sys, time, urllib.request, datetime as dt, collections
from zoneinfo import ZoneInfo
NY = ZoneInfo("America/New_York")
WATCH = "AAPL MSFT NVDA AMD TSLA META AMZN GOOGL NFLX AVGO PLTR MU COIN JPM XOM UBER".split()
budget, max_loss, max_order = (float(x) for x in (sys.argv[1:4] or [50000, 250, 15000]))
usable = budget * 0.9; SLIP = 0.0002  # 2 bps against us on entry and on stop/flat exits
def bars(sym):
    u = "https://query1.finance.yahoo.com/v8/finance/chart/%s?interval=5m&range=60d" % sym
    d = json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=30))
    r = d["chart"]["result"][0]; q = r["indicators"]["quote"][0]; days = collections.defaultdict(list)
    for i, t in enumerate(r["timestamp"]):
        if None in (q["open"][i], q["high"][i], q["low"][i], q["close"][i]): continue
        ts = dt.datetime.fromtimestamp(t, NY); hm = ts.hour * 60 + ts.minute
        if 570 <= hm < 960: days[ts.date()].append((hm, q["open"][i], q["high"][i], q["low"][i], q["close"][i], q["volume"][i] or 0))
    return days
data = {}
for s in WATCH: data[s] = bars(s); time.sleep(1)
alldays = sorted(set().union(*[set(d) for d in data.values()]))
trades = []
for day in alldays:
    sigs = []
    for s in WATCH:
        b = data[s].get(day)
        if not b or len(b) < 60: continue  # skip half days / gaps
        rng = [x for x in b if x[0] < 585]
        if len(rng) < 3: continue
        hi = max(x[2] for x in rng); lo = min(x[3] for x in rng); mid = (hi + lo) / 2; av = sum(x[5] for x in rng) / 3 or 1
        for i, x in enumerate(b):
            if x[0] < 585 or x[0] + 5 > 660: continue  # bar must close by 11:00
            if x[4] > hi: sigs.append((x[0], -x[5] / av, s, i, x[4], mid)); break
    sigs.sort(); used = 0.0; n = 0
    for t0, negv, s, i, close, mid in sigs:
        if n >= 3: break
        b = data[s][day]; entry = close * (1 + SLIP); stop = round(mid - 0.005, 2); risk = entry - stop
        if risk <= 0.01 * 0: continue
        if risk < entry * 0.001: continue  # stop too tight to survive the spread
        target = entry + 2 * risk
        qty = int(min(max_loss / risk, max_order / entry, (usable - used) / entry))
        if qty < 1 or (qty * risk < 0.25 * max_loss and qty * entry < 0.25 * max_order): continue
        used += qty * entry; n += 1; exitp, why = None, "flat"
        for x in b[i + 1:]:
            if x[0] >= 950: exitp = x[1] * (1 - SLIP); break
            if x[3] <= stop: exitp, why = min(stop, x[1]) * (1 - SLIP), "stop"; break
            if x[2] >= target: exitp, why = max(target, x[1]), "target"; break
        if exitp is None: exitp = b[-1][4] * (1 - SLIP)
        trades.append((day, s, qty, round(entry, 2), stop, round(target, 2), why, round(qty * (exitp - entry), 2)))
byday = collections.OrderedDict((d, 0.0) for d in alldays if any(len(data[s].get(d, [])) >= 60 for s in WATCH))
for t in trades: byday[t[0]] += t[7]
weeks = collections.OrderedDict()
for d, p in byday.items(): k = d - dt.timedelta(days=d.weekday()); weeks[k] = weeks.get(k, 0) + p
eq = peak = dd = 0
for p in byday.values(): eq += p; peak = max(peak, eq); dd = min(dd, eq - peak)
wins = [t for t in trades if t[7] > 0]; tot = sum(t[7] for t in trades)
print("Replay %s to %s: %d trading days, %d trades, %d wins (%.0f%%)" % (alldays[0], alldays[-1], len(byday), len(trades), len(wins), 100 * len(wins) / max(1, len(trades))))
print("Results: stop %d, target %d, flat at close %d" % tuple(sum(t[6] == k for t in trades) for k in ("stop", "target", "flat")))
print("Total P/L $%.2f   avg/day $%.2f   avg/week $%.2f   worst day $%.2f   best day $%.2f   max drawdown $%.2f" % (
    tot, tot / max(1, len(byday)), tot / max(1, len(weeks)), min(byday.values()), max(byday.values()), dd))
print("Green days %d, red %d, flat %d" % (sum(v > 0 for v in byday.values()), sum(v < 0 for v in byday.values()), sum(v == 0 for v in byday.values())))
print("\nWeek of      P/L"); [print("%s  %+9.2f" % (k, v)) for k, v in weeks.items()]
if "-q" not in sys.argv:
    print("\nTrades:"); [print("%s %-5s %4d @ %8.2f stop %8.2f tgt %8.2f  %-6s %+8.2f" % t) for t in trades]
