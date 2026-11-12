#!/usr/bin/env python3
"""4-hour CRT: the same idea as the daily version, on 4-hour candles, with 15-minute entries.

4-hour candles follow the CME day: 6 PM, 10 PM, 2 AM, 6 AM, 10 AM and 2 PM New York time.
Setup (bullish; bearish is the mirror): candle 1 = range; candle 2 sweeps below its low and closes back inside.
Entry during candle 3 (the next 4 hours): first 15m candle that closes above the high of the 4 before it.
Stop = candle 2's low, target = candle 1's high, exit at stop, target or 5 PM New York.
Grade (7 checks, same spirit as daily): 1 sweep + close inside, 2 strong close (beyond candle 1's midpoint),
3 the sweep also takes the low of the 6 candles before candle 1 (about a day), 4 with the daily trend
(last daily close vs its 20-day average), 5 fair value gap on the entry candle, 6 entry in London,
the NY open or the NY afternoon, 7 reward:risk >= 2.  A+ = 7, A = 6, B = 4-5, C = 3 or less.
"""
import datetime as dt
import backtest as bt

def block(ts):  # which 4-hour candle of the CME day a time belongs to
    return ((ts.hour - 18) % 24) // 4

def four_hour(bars):
    out = {}
    for ts, o, h, l, c in bars:
        if ts.hour == 17: continue
        k = (bt.session(ts), block(ts)); d = out.get(k)
        out[k] = [ts, o, h, l, c] if d is None else [d[0], d[1], max(d[2], h), min(d[3], l), c]
    return [(k, tuple(v)) for k, v in sorted(out.items())]

def trend_by_session(D):
    """session date -> (last daily close, its 20-day average), using only sessions before that date."""
    out = {}
    for i in range(21, len(D)):
        closes = [x[1][3] for x in D[i - 20:i]]
        out[D[i][0]] = (D[i - 1][1][3], sum(closes) / 20)
    return out

def trade(H, k, m15_by_key, m15_by_session, trend, side, cost):
    (_, (_, o1, h1, l1, c1)), (_, (_, o2, h2, l2, c2)), (key3, _) = H[k - 2], H[k - 1], H[k]
    s = 1 if side == "long" else -1
    if s == 1 and not (l2 < l1 and l1 < c2 < h1): return None
    if s == -1 and not (h2 > h1 and l1 < c2 < h1): return None
    sess = key3[0]
    if sess not in trend: return None
    last_close, sma = trend[sess]
    prior = H[max(0, k - 8):k - 2]
    checks = {"sweep_close": True,
              "strong_close": c2 > (h1 + l1) / 2 if s == 1 else c2 < (h1 + l1) / 2,
              "key_level": bool(prior) and (l2 < min(x[1][3] for x in prior) if s == 1 else h2 > max(x[1][2] for x in prior)),
              "trend": last_close > sma if s == 1 else last_close < sma}
    stop, target = (l2, h1) if s == 1 else (h2, l1)
    window = m15_by_key.get(key3, [])
    day = m15_by_session.get(sess, [])
    if len(window) < 5: return None
    entry = None
    for j in range(4, len(window)):
        ts, o, h, l, c = window[j]
        if (s == 1 and (l <= stop or h >= target)) or (s == -1 and (h >= stop or l <= target)): return None
        tm = ts.hour * 60 + ts.minute
        if 930 <= tm < 1080: continue
        prev = window[j - 4:j]
        if (s == 1 and c > max(b[2] for b in prev)) or (s == -1 and c < min(b[3] for b in prev)):
            entry = (j, ts, c); break
    if not entry: return None
    j, ts, px = entry
    risk = (px - stop) * s
    if risk <= 0: return None
    fvg = (window[j][3] > window[j - 2][2]) if s == 1 else (window[j][2] < window[j - 2][3])
    t = ts.hour * 60 + ts.minute
    checks.update({"fvg": fvg, "session": 120 <= t < 300 or 510 <= t < 660 or 810 <= t < 930,
                   "rr2": (target - px) * s / risk >= 2})
    after = [b for b in day if b[0] > ts]
    out, exit_px = "close", (after[-1][4] if after else px)
    for b in after:
        if (s == 1 and b[3] <= stop) or (s == -1 and b[2] >= stop): out, exit_px = "stop", stop; break
        if (s == 1 and b[2] >= target) or (s == -1 and b[3] <= target): out, exit_px = "target", target; break
    pts = (exit_px - px) * s - cost
    score = sum(checks.values())
    g = "A+" if score == 7 else "A" if score == 6 else "B" if score >= 4 else "C"
    return {"date": str(sess), "candle": H[k][1][0].strftime("%H:%M"), "side": side, "grade": g, "score": score,
            "entry_time": ts.strftime("%H:%M"), "entry": round(px, 4), "stop": round(stop, 4), "target": round(target, 4),
            "risk_pts": round(risk, 4), "result": out, "points": round(pts, 4), "R": round(pts / risk, 2),
            "fails": [k_ for k_, v in checks.items() if not v]}

def all_trades(h1_path, m15_path, cost):
    D = bt.daily(bt.bars(h1_path)); trend = trend_by_session(D)
    m15 = bt.bars(m15_path); first = bt.session(m15[0][0])
    by_key, by_sess = {}, {}
    for b in m15:
        if b[0].hour == 17: continue
        by_key.setdefault((bt.session(b[0]), block(b[0])), []).append(b)
        by_sess.setdefault(bt.session(b[0]), []).append(b)
    H = four_hour(bt.bars(h1_path))
    out = []
    for k in range(8, len(H)):
        if H[k][0][0] <= first: continue
        for side in ("long", "short"):
            t = trade(H, k, by_key, by_sess, trend, side, cost)
            if t: out.append(t)
    return out
