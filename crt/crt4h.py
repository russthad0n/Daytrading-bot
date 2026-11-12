#!/usr/bin/env python3
"""4-hour CRT: the same idea as the daily version, on 4-hour candles, with 15-minute entries.

4-hour candles follow the CME day: 6 PM, 10 PM, 2 AM, 6 AM, 10 AM and 2 PM New York time.
Setup (bullish; bearish is the mirror): candle 1 = range; candle 2 sweeps below its low and closes back inside.
Signal during candle 3 (the next 4 hours): first 15m candle that closes above the high of the 4 before it.
v2 entry: a limit order halfway back into that breakout candle (filled within 2 hours, else no trade).
Stop = candle 2's low, target = candle 1's high. Half exits at the target; the other half then moves its stop to
the entry and aims for 3R. Anything open exits at 5 PM New York.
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

GOOD = ("strong_close", "key_level", "fvg", "session")  # the checks that helped in testing (trend and RR>=2 did not)

def trade(H, k, m15_by_key, m15_by_session, trend, side, cost):
    """v2: grade on the 4 helpful checks; enter on a pullback; take half at the CRT target and let half run."""
    (_, (_, o1, h1, l1, c1)), (_, (_, o2, h2, l2, c2)), (key3, _) = H[k - 2], H[k - 1], H[k]
    s = 1 if side == "long" else -1
    if s == 1 and not (l2 < l1 and l1 < c2 < h1): return None
    if s == -1 and not (h2 > h1 and l1 < c2 < h1): return None
    sess = key3[0]
    if sess not in trend: return None
    prior = H[max(0, k - 8):k - 2]
    fails = []
    if not (c2 > (h1 + l1) / 2 if s == 1 else c2 < (h1 + l1) / 2): fails.append("strong_close")
    if not (bool(prior) and (l2 < min(x[1][3] for x in prior) if s == 1 else h2 > max(x[1][2] for x in prior))):
        fails.append("key_level")
    stop, target = (l2, h1) if s == 1 else (h2, l1)
    window = m15_by_key.get(key3, []); day = m15_by_session.get(sess, [])
    if len(window) < 5: return None
    j = None
    for jj in range(4, len(window)):  # 1) the structure break on 15 minutes
        ts, o, h, l, c = window[jj]
        if (s == 1 and (l <= stop or h >= target)) or (s == -1 and (h >= stop or l <= target)): return None
        tm = ts.hour * 60 + ts.minute
        if 930 <= tm < 1080: continue
        prev = window[jj - 4:jj]
        if (s == 1 and c > max(b[2] for b in prev)) or (s == -1 and c < min(b[3] for b in prev)): j = jj; break
    if j is None: return None
    bts = window[j][0]
    if not ((window[j][3] > window[j - 2][2]) if s == 1 else (window[j][2] < window[j - 2][3])): fails.append("fvg")
    t = bts.hour * 60 + bts.minute
    if not (120 <= t < 300 or 510 <= t < 660 or 810 <= t < 930): fails.append("session")
    grade = {5: "A+", 4: "A", 3: "B"}.get(1 + sum(c not in fails for c in GOOD), "C")
    # 2) limit order halfway back into the breakout candle (at least a quarter of the way from the stop); wait up to 2 hours
    o_, c_ = window[j][1], window[j][4]
    lim = (o_ + c_) / 2 if o_ != c_ else c_
    lim = max(lim, stop + (c_ - stop) * 0.25) if s == 1 else min(lim, stop - (stop - c_) * 0.25)
    after = [b for b in day if b[0] > bts]; fill = None
    for i, b in enumerate(after[:8]):
        if (s == 1 and b[3] <= stop) or (s == -1 and b[2] >= stop): return None
        if (s == 1 and b[2] >= target) or (s == -1 and b[3] <= target): return None
        if (s == 1 and b[3] <= lim) or (s == -1 and b[2] >= lim): fill = i; break
    if fill is None: return None
    px, fill_ts, after = lim, after[fill][0], after[fill + 1:]
    risk = (px - stop) * s
    if risk <= 0: return None
    def hits_stop(b, st): return (s == 1 and b[3] <= st) or (s == -1 and b[2] >= st)
    def hits(b, tg): return tg is not None and ((s == 1 and b[2] >= tg) or (s == -1 and b[3] <= tg))
    last = after[-1][4] if after else px
    # 3) half 1: stop or CRT target or the close.  half 2: same until the target, then stop to entry, aim for 3R
    ex1, res1, hit = last, "close", None
    for i, b in enumerate(after):
        if hits_stop(b, stop): ex1, res1 = stop, "stop"; break
        if hits(b, target): ex1, res1, hit = target, "target", i; break
    if hit is None: ex2, res2 = ex1, res1
    else:
        far = px + s * 3 * risk
        far = far if (far - target) * s > 0 else None
        ex2, res2 = last, "runner close"
        for b in after[hit + 1:]:
            if hits_stop(b, px): ex2, res2 = px, "runner break-even"; break
            if hits(b, far): ex2, res2 = far, "runner 3R"; break
    pts = ((ex1 - px) * s + (ex2 - px) * s) / 2 - cost
    result = res1 if hit is None else "target + " + res2
    return {"date": str(sess), "candle": H[k][1][0].strftime("%H:%M"), "side": side, "grade": grade,
            "score": 1 + sum(c not in fails for c in GOOD), "entry_time": fill_ts.strftime("%H:%M"),
            "signal_time": bts.strftime("%H:%M"), "entry": round(px, 4), "stop": round(stop, 4),
            "target": round(target, 4), "risk_pts": round(risk, 4), "result": result, "points": round(pts, 4),
            "R": round(pts / risk, 2), "fails": fails}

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
