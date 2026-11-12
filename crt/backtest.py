#!/usr/bin/env python3
"""CRT backtest on NQ futures: daily candles for the setup, 15-minute candles for the entry.

Daily candle = CME session, 6 PM to 5 PM New York time (as on most futures charts).
Setup (bullish; bearish is the mirror):
  candle 1 = range (H1, L1); candle 2 sweeps below L1 and closes back inside the range.
Trade on candle 3 (the next session), on 15-minute candles:
  entry  = first 15m candle (any time from the 6 PM open until 3:30 PM New York) that closes above the high of the 4 candles before it (structure break)
  stop   = the low of candle 2 (beyond the sweep), target = H1 (other side of the range)
  exit   = stop, target, or the end of candle 3's session (5 PM New York)
Grade (7 checks): 1 sweep + close inside, 2 strong close (beyond the range midpoint), 3 the sweep also
takes the low of the 5 sessions before candle 1, 4 with the trend (close vs 20-day average),
5 the break candle leaves a fair value gap, 6 entry in London (2-5 AM NY), NY open (8:30-11 AM) or NY afternoon (1:30-3:30 PM),
7 reward:risk at entry >= 2.  A+ = 7/7, A = 6, B = 4-5, C = 3 or less.
Costs: 1 NQ point per round trip (commission + slippage). Same-candle stop and target = stop first.
"""
import json, sys, datetime as dt
from zoneinfo import ZoneInfo
NY = ZoneInfo("America/New_York")
COST = 1.0

def bars(path):
    r = json.load(open(path))["chart"]["result"][0]; q = r["indicators"]["quote"][0]; out = []
    for i, t in enumerate(r["timestamp"]):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c): continue
        out.append((dt.datetime.fromtimestamp(t, NY), o, h, l, c))
    return out

def duka(folder):
    """Dukascopy 1-minute files (one UTC day each) -> 15-minute bars in New York time."""
    import lzma, os, struct
    out, cur = [], None
    for name in sorted(os.listdir(folder)):
        raw = open(os.path.join(folder, name), "rb").read()
        if not raw: continue
        b = lzma.decompress(raw); day = dt.datetime.fromisoformat(name[:10]).replace(tzinfo=dt.timezone.utc)
        for k in range(len(b) // 24):
            sec, o, c, l, h, v = struct.unpack(">5if", b[k * 24:k * 24 + 24])
            if v == 0 and o == c == l == h: continue  # no trading that minute
            ts = (day + dt.timedelta(seconds=sec)).astimezone(NY)
            key = ts.replace(minute=ts.minute - ts.minute % 15, second=0)
            o, h, l, c = o / 1000, h / 1000, l / 1000, c / 1000
            if cur and cur[0] == key: cur = [key, cur[1], max(cur[2], h), min(cur[3], l), c]
            else:
                if cur: out.append(tuple(cur))
                cur = [key, o, h, l, c]
    if cur: out.append(tuple(cur))
    return out

def session(ts):  # CME session date: a bar at/after 6 PM belongs to the next day's session
    d = ts.date() + dt.timedelta(days=1) if ts.hour >= 18 else ts.date()
    while d.weekday() >= 5: d += dt.timedelta(days=1)
    return d

def daily(hourly):
    days = {}
    for ts, o, h, l, c in hourly:
        if ts.hour == 17: continue  # daily maintenance break
        k = session(ts); d = days.get(k)
        days[k] = [o, h, l, c] if d is None else [d[0], max(d[1], h), min(d[2], l), c]
    return sorted(days.items())

def grade_and_trade(D, i, m15, side, cost=None):
    cost = COST if cost is None else cost
    (d1, (o1, h1, l1, c1)), (d2, (o2, h2, l2, c2)), (d3, _) = D[i - 2], D[i - 1], D[i]
    s = 1 if side == "long" else -1
    if side == "long" and not (l2 < l1 and l1 < c2 < h1): return None
    if side == "short" and not (h2 > h1 and l1 < c2 < h1): return None
    mid = (h1 + l1) / 2
    prior = D[max(0, i - 7):i - 2]
    sma = sum(x[1][3] for x in D[max(0, i - 21):i - 1]) / len(D[max(0, i - 21):i - 1])
    checks = {"sweep_close": True,
              "strong_close": c2 > mid if s == 1 else c2 < mid,
              "key_level": bool(prior) and (l2 < min(x[1][2] for x in prior) if s == 1 else h2 > max(x[1][1] for x in prior)),
              "trend": c2 > sma if s == 1 else c2 < sma}
    stop, target = (l2, h1) if s == 1 else (h2, l1)
    day = [b for b in m15 if session(b[0]) == d3 and b[0].hour != 17]
    if len(day) < 10: return None
    entry = None
    for j in range(4, len(day)):
        ts, o, h, l, c = day[j]
        if (s == 1 and (l <= stop or h >= target)) or (s == -1 and (h >= stop or l <= target)): return None  # done before any entry
        prev = day[j - 4:j]
        tm = ts.hour * 60 + ts.minute
        if 930 <= tm < 1080: continue  # no new entries in the last 90 minutes before the 5 PM close
        if (s == 1 and c > max(b[2] for b in prev)) or (s == -1 and c < min(b[3] for b in prev)):
            entry = (j, ts, c); break
    if not entry: return None
    j, ts, px = entry
    risk = (px - stop) * s
    if risk <= 0: return None
    fvg = (day[j][3] > day[j - 2][2]) if s == 1 else (day[j][2] < day[j - 2][3])
    t = ts.hour * 60 + ts.minute
    checks.update({"fvg": fvg, "session": 120 <= t < 300 or 510 <= t < 660 or 810 <= t < 930,
                   "rr2": (target - px) * s / risk >= 2})
    out, exit_px, exit_ts = "close", day[-1][4], day[-1][0]
    for b in day[j + 1:]:
        if (s == 1 and b[3] <= stop) or (s == -1 and b[2] >= stop): out, exit_px, exit_ts = "stop", stop, b[0]; break
        if (s == 1 and b[2] >= target) or (s == -1 and b[3] <= target): out, exit_px, exit_ts = "target", target, b[0]; break
    pts = (exit_px - px) * s - cost
    score = sum(checks.values())
    g = "A+" if score == 7 else "A" if score == 6 else "B" if score >= 4 else "C"
    return {"date": str(d3), "side": side, "grade": g, "score": score, "entry_time": ts.strftime("%H:%M"),
            "entry": round(px, 4), "stop": round(stop, 4), "target": round(target, 4), "risk_pts": round(risk, 4),
            "result": out, "points": round(pts, 4), "R": round(pts / risk, 2), "fails": [k for k, v in checks.items() if not v]}

def main(h_path, m_path):
    if h_path == "duka": m15 = duka(m_path); D = daily(m15)
    else: D = daily(bars(h_path)); m15 = bars(m_path)
    first = D[21][0] if h_path == "duka" else session(m15[0][0])  # need 20 days of history for the trend check
    trades = [t for i in range(2, len(D)) if D[i][0] > first for side in ("long", "short")
              for t in [grade_and_trade(D, i, m15, side)] if t]
    for t in trades:
        print("%s %-5s %-2s %d/7 %s entry %.2f stop %.2f target %.2f  %-6s %+7.2f pts %+5.2fR  fails: %s" % (
            t["date"], t["side"], t["grade"], t["score"], t["entry_time"], t["entry"], t["stop"], t["target"],
            t["result"], t["points"], t["R"], ",".join(t["fails"]) or "-"))
    print("\nWindow: %s to %s (%d sessions with 15m data)" % (first, D[-1][0], sum(1 for d in D if d[0] >= first)))
    print("%-5s %6s %6s %8s %8s %10s %12s" % ("grade", "trades", "win%", "avg R", "total R", "total pts", "MNQ $ (1 ct)"))
    for g in ["A+", "A", "B", "C", "all"]:
        ts_ = [t for t in trades if g == "all" or t["grade"] == g]
        if not ts_: print("%-5s %6d" % (g, 0)); continue
        w = sum(t["points"] > 0 for t in ts_); R = sum(t["R"] for t in ts_); P = sum(t["points"] for t in ts_)
        print("%-5s %6d %5.0f%% %+8.2f %+8.2f %+10.1f %+12.0f" % (g, len(ts_), 100 * w / len(ts_), R / len(ts_), R, P, P * 2))
    json.dump(trades, open("crt_trades.json", "w"), indent=1)

if __name__ == "__main__":
    main(*(sys.argv[1:3] or ["data/NQ_1h.json", "data/NQ_15m.json"]))
