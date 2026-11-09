#!/usr/bin/env python3
"""CRT paper-trading bot (simulated ledger): daily CRT setups, 15-minute entries, on NQ, ES, Gold and Dow futures.

Run once each weekday after the CME close (5 PM New York). For every finished session it finds the CRT setups,
grades them A+ to C (see backtest.py), simulates the trade on 15-minute candles, and appends it to ledger.json.
Only A+ and A setups count as the bot's trades; lower grades are logged for comparison.
Usage: crt_bot.py update [--backfill] | report
"""
import datetime as dt, json, os, sys, time, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backtest as bt

HERE = os.path.dirname(os.path.abspath(__file__)); DATA = os.path.join(HERE, "data"); LEDGER = os.path.join(HERE, "ledger.json")
# market: (Yahoo symbol, micro contract, $ per point for 1 micro, round-trip cost in points)
MARKETS = {"NQ": ("NQ=F", "MNQ", 2.0, 1.0), "ES": ("ES=F", "MES", 5.0, 0.5),
           "GC": ("GC=F", "MGC", 10.0, 0.3), "YM": ("YM=F", "MYM", 0.5, 2.0)}
TAKE = ("A+", "A")
URL = "https://query1.finance.yahoo.com/v8/finance/chart/%s?interval=%s&range=%s&includePrePost=true"

def fetch(sym, interval, rng, path):
    wait = 5
    for _ in range(6):
        try:
            with urllib.request.urlopen(URL % (sym, interval, rng), timeout=30) as r: data = r.read()
            with open(path, "wb") as f: f.write(data)
            return True
        except (urllib.error.URLError, OSError) as e:
            print("  %s %s: %s, retrying in %ds" % (sym, interval, e, wait), flush=True); time.sleep(wait); wait *= 2
    return False

def load():
    try: return json.load(open(LEDGER))
    except (OSError, ValueError): return {"trades": []}

def update(backfill=False):
    os.makedirs(DATA, exist_ok=True)
    led = load(); have = {(t["market"], t["date"], t["side"]) for t in led["trades"]}
    now = dt.datetime.now(bt.NY)
    last_done = now.date() if now.hour >= 17 else now.date() - dt.timedelta(days=1)  # sessions finished by now
    added = 0
    for mkt, (sym, micro, usd, cost) in MARKETS.items():
        h, m = os.path.join(DATA, mkt + "_1h.json"), os.path.join(DATA, mkt + "_15m.json")
        if not (fetch(sym, "1h", "730d" if backfill else "90d", h) and fetch(sym, "15m", "60d", m)):
            print("%s: no data today, skipped" % mkt); continue
        time.sleep(2)
        D = bt.daily(bt.bars(h)); m15 = bt.bars(m); first = bt.session(m15[0][0])
        for i in range(22, len(D)):
            if D[i][0] <= first or D[i][0] > last_done: continue
            for side in ("long", "short"):
                if (mkt, str(D[i][0]), side) in have: continue
                t = bt.grade_and_trade(D, i, m15, side, cost)
                if not t: continue
                t.update({"market": mkt, "micro": micro, "usd_1_micro": round(t["points"] * usd, 2),
                          "taken": t["grade"] in TAKE, "source": "backfill" if backfill else "live"})
                led["trades"].append(t); added += 1
    led["trades"].sort(key=lambda t: (t["date"], t["market"], t["side"]))
    json.dump(led, open(LEDGER, "w"), indent=1)
    print("added %d setups; ledger has %d" % (added, len(led["trades"])))

def stats(ts):
    if not ts: return "   0 trades"
    w = sum(t["points"] > 0 for t in ts); R = sum(t["R"] for t in ts); usd = sum(t["usd_1_micro"] for t in ts)
    return "%4d trades  win %3.0f%%  avg %+.2fR  total %+6.2fR  %+8.0f $ (1 micro)" % (len(ts), 100 * w / len(ts), R / len(ts), R, usd)

def report():
    T = load()["trades"]
    for label, sel in (("ALL (backfill + live)", T), ("LIVE only", [t for t in T if t["source"] == "live"])):
        print("== %s" % label)
        print("  bot's trades (A+/A):  %s" % stats([t for t in sel if t["taken"]]))
        for mkt in MARKETS:
            print("  %-3s" % mkt)
            for g in ("A+", "A", "B", "C"):
                print("     %-2s %s" % (g, stats([t for t in sel if t["market"] == mkt and t["grade"] == g])))
    today = [t for t in T if t["source"] == "live"][-8:]
    if today:
        print("== latest live setups")
        for t in today:
            print("  %s %s %-5s %-2s %s entry %s stop %s target %s -> %s %+.2fR (%+.0f $/micro)%s" % (
                t["date"], t["market"], t["side"], t["grade"], t["entry_time"], t["entry"], t["stop"], t["target"],
                t["result"], t["R"], t["usd_1_micro"], "  [TAKEN]" if t["taken"] else ""))

if __name__ == "__main__":
    cmd = (sys.argv + ["report"])[1]
    if cmd == "update": update("--backfill" in sys.argv)
    report()
