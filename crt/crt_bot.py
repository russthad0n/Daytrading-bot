#!/usr/bin/env python3
"""CRT paper-trading bot (simulated ledger) on micro futures. Two strategies, each with its own practice balance:

  daily  - daily CRT (backtest.py), 15-minute entries, on MNQ, MES, MGC, MYM. 1 micro per trade.
  4h     - 4-hour CRT v2 (crt4h.py), pullback entries on 15 minutes, half out at target + half runner, on MNQ, MES, MGC, MYM, M2K, MCL, SIL, M6E.
           Graded on the 4 checks that helped in testing (strong close, key level swept, fair value gap, session):
           A+ = sweep + all 4, A = 3 of 4, B = 2 of 4. Sized to about $150 of risk with whole micros.

Rules for both: A+, A and B setups are traded; C is only logged. 1 trade per market per day per strategy.
Skip a trade if 1 micro would risk more than $500. Loss stops per strategy: after net -$600 in a day no new trades\nuntil the next session; after net -$1,000 in a week none until Monday (open trades still run to their stop/target).\nFills are simulated on completed 15-minute candles.
Run once each weekday after the CME close (5 PM New York).
Usage: crt_bot.py update [--backfill=4h,daily] | report
"""
import datetime as dt, json, os, sys, time, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backtest as bt
import crt4h

HERE = os.path.dirname(os.path.abspath(__file__)); DATA = os.path.join(HERE, "data"); LEDGER = os.path.join(HERE, "ledger.json")
# market: (Yahoo symbol, micro contract, $ per 1.00 price move for 1 micro, round-trip cost in price units)
MARKETS = {"NQ": ("NQ=F", "MNQ", 2.0, 1.0), "ES": ("ES=F", "MES", 5.0, 0.5),
           "GC": ("GC=F", "MGC", 10.0, 0.3), "YM": ("YM=F", "MYM", 0.5, 2.0),
           "RTY": ("RTY=F", "M2K", 5.0, 0.3), "CL": ("CL=F", "MCL", 100.0, 0.03),
           "SI": ("SI=F", "SIL", 1000.0, 0.01), "6E": ("6E=F", "M6E", 12500.0, 0.0001)}
STRATS = {"daily": {"markets": ["NQ", "ES", "GC", "YM"], "target_risk": None, "name": "Daily CRT"},
          "4h": {"markets": list(MARKETS), "target_risk": 150, "name": "4-hour CRT v2"}}
TAKE = ("A+", "A", "B")
LIVE_START = {"daily": "2026-11-11", "4h": "2026-11-12"}  # first live session; older setups are history, never "live"
MAX_RISK_USD = 500       # skip trades where 1 micro risks more than this
START_BALANCE = 10000    # practice balance per strategy
GOOD_4H = ("strong_close", "key_level", "fvg", "session")
URL = "https://query1.finance.yahoo.com/v8/finance/chart/%s?interval=%s&range=%s&includePrePost=true"
UA = "Mozilla/5.0 (compatible; daytrading-bot-crt/1.0; paper-trading research)"

def fetch(sym, interval, rng, path):
    wait = 30
    for _ in range(4):
        try:
            req = urllib.request.Request(URL % (sym, interval, rng), headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r: data = r.read()
            with open(path, "wb") as f: f.write(data)
            return True
        except (urllib.error.URLError, OSError) as e:
            print("  %s %s: %s, retrying in %ds" % (sym, interval, e, wait), flush=True); time.sleep(wait); wait *= 2
    return False

def window(hhmm):
    h, m = map(int, hhmm.split(":")); x = h * 60 + m
    return ("evening" if x >= 1080 or x < 120 else "london" if x < 300 else "ny_open" if 510 <= x < 660
            else "ny_afternoon" if 810 <= x < 930 else "other")

def v2_grade(t):
    n = 1 + sum(ck not in t["fails"] for ck in GOOD_4H)
    return {5: "A+", 4: "A", 3: "B"}.get(n, "C")

def load():
    try: led = json.load(open(LEDGER))
    except (OSError, ValueError): led = {"trades": []}
    for t in led["trades"]:  # trades from before there were two strategies
        t.setdefault("strategy", "daily"); t.setdefault("candle", "daily"); t.setdefault("contracts", 1)
        t.setdefault("usd", t.get("usd_1_micro", 0.0))
    return led

def setups(strategy, mkt, h, m, cost, last_done):
    if strategy == "daily":
        D = bt.daily(bt.bars(h)); m15 = bt.bars(m); first = bt.session(m15[0][0]); out = []
        for i in range(22, len(D)):
            if D[i][0] <= first or D[i][0] > last_done: continue
            for side in ("long", "short"):
                t = bt.grade_and_trade(D, i, m15, side, cost)
                if t: t["candle"] = "daily"; out.append(t)
        return out
    out = [t for t in crt4h.all_trades(h, m, cost) if dt.date.fromisoformat(t["date"]) <= last_done]
    for t in out: t["grade_v1"] = t["grade"]; t["grade"] = v2_grade(t)
    return out

DAILY_STOP_USD = 600     # after net -$600 in a day, no new trades until the next session (per strategy)
WEEKLY_STOP_USD = 1000   # after net -$1,000 in a week, no new trades until next Monday (per strategy)

def update(backfill=()):
    os.makedirs(DATA, exist_ok=True)
    led = load(); have = {(t["strategy"], t["market"], t["date"], t["side"], t["candle"]) for t in led["trades"]}
    now = dt.datetime.now(bt.NY)
    last_done = now.date() if now.hour >= 17 else now.date() - dt.timedelta(days=1)  # sessions finished by now
    cand = []
    for mkt, (sym, micro, usd, cost) in MARKETS.items():
        h, m = os.path.join(DATA, mkt + "_1h.json"), os.path.join(DATA, mkt + "_15m.json")
        if not (fetch(sym, "1h", "120d", h) and fetch(sym, "15m", "60d", m)):
            print("%s: no data today, skipped" % mkt); continue
        time.sleep(2)
        for strategy, cfg in STRATS.items():
            if mkt in cfg["markets"]:
                cand += [(strategy, mkt, t) for t in setups(strategy, mkt, h, m, cost, last_done)
                         if (strategy, mkt, t["date"], t["side"], t["candle"]) not in have
                         and (strategy in backfill or t["date"] >= LIVE_START[strategy])]
    # decide in time order across all markets (a session starts at 6 PM New York), so the loss stops see earlier trades
    order = lambda t: (t["date"], t["entry_time"] < "18:00", t["entry_time"])
    added = 0
    for strategy, mkt, t in sorted(cand, key=lambda c: (c[0],) + order(c[2])):
        cfg = STRATS[strategy]; sym, micro, usd, cost = MARKETS[mkt]
        r1 = t["risk_pts"] * usd
        n = 1 if not cfg["target_risk"] else max(1, int(cfg["target_risk"] // r1)) if r1 > 0 else 1
        mine = [x for x in led["trades"] if x["strategy"] == strategy and x["taken"]]
        d = dt.date.fromisoformat(t["date"]); monday = d - dt.timedelta(days=d.weekday())
        earlier = [x for x in mine if order(x) < order(t)]
        day_pnl = sum(x["usd"] for x in earlier if x["date"] == t["date"])
        week_pnl = sum(x["usd"] for x in earlier if monday <= dt.date.fromisoformat(x["date"]) <= d)
        taken_today = any(x["market"] == mkt and x["date"] == t["date"] for x in mine)
        why = ("grade C" if t["grade"] not in TAKE
               else "1 micro risks $%.0f, over the $%d cap" % (r1, MAX_RISK_USD) if r1 > MAX_RISK_USD
               else "already traded %s today" % mkt if taken_today
               else "daily stop: down $%.0f today" % -day_pnl if day_pnl <= -DAILY_STOP_USD
               else "weekly stop: down $%.0f this week" % -week_pnl if week_pnl <= -WEEKLY_STOP_USD else "")
        t.update({"strategy": strategy, "market": mkt, "micro": micro, "contracts": n,
                  "risk_usd": round(r1 * n, 2), "usd_1_micro": round(t["points"] * usd, 2),
                  "usd": round(t["points"] * usd * n, 2), "taken": not why, "skip_reason": why,
                  "window": window(t["entry_time"]), "source": "backfill" if strategy in backfill else "live"})
        if why.startswith(("daily stop", "weekly stop")): print("LOSS STOP:", strategy, mkt, t["date"], why)
        led["trades"].append(t); added += 1
    led["trades"].sort(key=lambda t: (t["strategy"],) + order(t))
    json.dump(led, open(LEDGER, "w"), indent=1)
    print("added %d setups; ledger has %d" % (added, len(led["trades"])))

def stats(ts):
    if not ts: return "   0 trades"
    w = sum(t["points"] > 0 for t in ts); R = sum(t["R"] for t in ts); usd = sum(t["usd"] for t in ts)
    return "%4d trades  won %3.0f%%  avg %+.2fR  total %+6.2fR  %+8.0f $" % (len(ts), 100 * w / len(ts), R / len(ts), R, usd)

def report():
    T = load()["trades"]
    for strategy, cfg in STRATS.items():
        S = [t for t in T if t["strategy"] == strategy]
        live = [t for t in S if t["source"] == "live" and t["taken"]]
        pnl = sum(t["usd"] for t in live)
        sizing = "about $%d risk per trade" % cfg["target_risk"] if cfg["target_risk"] else "1 micro per trade"
        print("######## %s (%s; %s)" % (cfg["name"], ", ".join(MARKETS[m][1] for m in cfg["markets"]), sizing))
        print("== PRACTICE BALANCE: $%s  (started at $%s, %+.0f $ from %d live trades)" % (
            format(round(START_BALANCE + pnl, 2), ",.2f"), format(START_BALANCE, ","), pnl, len(live)))
        bf = [t for t in S if t["source"] == "backfill" and t["taken"]]
        if bf: print("   backfill (before going live): %s" % stats(bf))
        for label, sel in (("LIVE", [t for t in S if t["source"] == "live"]), ("ALL (backfill + live)", S)):
            tk = [t for t in sel if t["taken"]]
            print("== %s  bot's trades: %s" % (label, stats(tk)))
            for g in ("A+", "A", "B"): print("     grade %-2s     %s" % (g, stats([t for t in tk if t["grade"] == g])))
            print("     (C, not traded) %s" % stats([t for t in sel if t["grade"] == "C"]))
            for w in ("evening", "london", "ny_open", "ny_afternoon", "other"):
                s = [t for t in tk if t.get("window") == w]
                if s: print("     %-13s %s" % (w, stats(s)))
            for mkt in cfg["markets"]:
                s = [t for t in tk if t["market"] == mkt]
                if s: print("     %-4s %-8s %s" % (MARKETS[mkt][1], "", stats(s)))
    latest = [t for t in T if t["source"] == "live"][-15:]
    if latest:
        print("######## latest live setups (times are New York)")
        for t in latest:
            print("  %s %-5s %-4s %-5s %-2s %s entry %s stop %s target %s -> %s %+.2fR %+.0f $ (%d micro)%s" % (
                t["date"], t["strategy"], t["micro"], t["side"], t["grade"], t["entry_time"], t["entry"], t["stop"],
                t["target"], t["result"], t["R"], t["usd"], t["contracts"],
                "  [TAKEN]" if t["taken"] else "  (skipped: %s)" % t.get("skip_reason", "")))

if __name__ == "__main__":
    cmd = (sys.argv + ["report"])[1]
    bf = next((a.split("=", 1)[1].split(",") for a in sys.argv if a.startswith("--backfill=")), ())
    if cmd == "update": update(tuple(bf))
    report()
