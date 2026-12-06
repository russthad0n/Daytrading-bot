#!/usr/bin/env python3
# Paper auto-trader: opening-range breakouts via the trader-* skills, sent to Alpaca PAPER. Usage: bot.py run|flatten|report
import datetime as dt, json, os, subprocess, sys, time, urllib.request, urllib.error, urllib.parse
from zoneinfo import ZoneInfo
SK = os.path.expanduser("~/.claude/skills"); HOME = os.path.expanduser("~/autotrader")
API = "https://paper-api.alpaca.markets/v2"; NY = ZoneInfo("America/New_York"); STATE = "trader/state/broker.json"
WATCH = "AAPL MSFT NVDA AMD TSLA META AMZN GOOGL NFLX AVGO PLTR MU COIN JPM XOM UBER".split()
# Simulated $50k prop account (no margin): $45k usable after the 10% buffer, a third per trade so 3 slots fill.
CFG = {"budget": 50000, "cash_buffer_pct": 10, "max_position_pct": 30, "max_order_usd": 15000, "min_order_usd": 5,
       "max_loss_per_trade_usd": 250, "max_daily_loss_usd": 750, "max_trades_per_day": 3, "max_orders_per_day": 10,
       "min_reward_risk": 1.0, "require_stop": True, "no_entries_before": "09:45", "no_entries_after": "11:00",
       "flat_by": "15:55", "fractional": False, "broker": "alpaca", "paper": True, "blocked": [], "pdt_guard": False,
       "allow_options": False, "allow_margin": False, "allow_short": False}
# Prop rules tracked on top of the $100k Alpaca paper account: balance = $50k + P/L since the start date.
# End-of-day trailing drawdown of $2,000 that stops trailing at the starting balance; target +$3,000.
PROP = {"size": 50000, "start": "2026-12-07", "base_equity": 100883.96, "trailing_dd": 2000, "profit_target": 3000}
def prop_status():
    eq = float(api("GET", "/account")["equity"]); bal = lambda e: PROP["size"] + e - PROP["base_equity"]
    try: hist = [float(e) for e in api("GET", "/account/portfolio/history?timeframe=1D&start=%sT00:00:00Z" % PROP["start"]).get("equity") or [] if e]
    except Exception: hist = []
    hw = max([PROP["size"]] + [bal(e) for e in hist]); floor = min(hw - PROP["trailing_dd"], PROP["size"])
    return round(bal(eq), 2), round(hw, 2), round(floor, 2)
def now(): return dt.datetime.now(NY)
def log(msg):
    line = "%s  %s" % (now().strftime("%Y-%m-%d %H:%M:%S ET"), msg); print(line, flush=True)
    with open("trader/bot.log", "a") as f: f.write(line + "\n")
def skill(*args):
    r = subprocess.run([sys.executable, *args], capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr
def api(method, path, body=None):
    if "paper-api" not in API: raise SystemExit("refusing: not the paper endpoint")
    data = json.dumps(body).encode() if body is not None else None
    hdr = {"Content-Type": "application/json"}
    if os.environ.get("APCA_API_KEY_ID"):  # on GitHub Actions the keys come from repository secrets; in Claude the proxy adds them
        hdr.update({"APCA-API-KEY-ID": os.environ["APCA_API_KEY_ID"], "APCA-API-SECRET-KEY": os.environ.get("APCA_API_SECRET_KEY", "")})
    req = urllib.request.Request(API + path, method=method, headers=hdr, data=data)
    with urllib.request.urlopen(req, timeout=20) as r: t = r.read(); return json.loads(t) if t else {}
def load(p, d):
    try: return json.load(open(p))
    except (OSError, ValueError): return d
def save(p, obj): json.dump(obj, open(p, "w"), indent=2)
def parse(out):
    try: return json.loads(out[out.index("{"):])
    except ValueError: return None
def todays(today): return [r for r in load(STATE, {"orders": []})["orders"] if r.get("date") == today]
def sync_state(today):
    """Add today's bot orders that Alpaca has but this machine doesn't know about (e.g. placed by the copy running on
    GitHub), so two copies of the bot share the 3-trade limit, the budget and the no-repeat rule."""
    try:
        start = now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        orders = api("GET", "/orders?status=all&nested=true&limit=100&after=" + urllib.parse.quote(start))
    except Exception as e:
        return log("could not read today's orders from Alpaca: %s" % e)
    st = load(STATE, {"orders": []}); known = {r["symbol"] for r in st["orders"] if r.get("date") == today}
    for o in orders:
        if not str(o.get("client_order_id", "")).startswith("bot-" + today) or o.get("side") != "buy" or o["symbol"] in known: continue
        if o.get("status") in ("rejected", "canceled", "expired") and not float(o.get("filled_qty") or 0): continue
        stop = next((float(x["stop_price"]) for x in o.get("legs") or [] if x.get("stop_price")), None)
        entry = float(o.get("filled_avg_price") or 0) or (stop * 1.01 if stop else 0)
        qty = float(o["qty"])
        st["orders"].append({"at": o.get("submitted_at"), "date": today, "symbol": o["symbol"], "side": "buy", "qty": o["qty"],
                             "kind": "entry", "max_loss": round(qty * (entry - stop), 2) if stop else 100, "stop": stop or 0,
                             "entry": entry, "status": "placed", "broker_order_id": o["id"], "reply": "synced from Alpaca"})
        known.add(o["symbol"]); log("%s: already bought today by the other copy of the bot (synced from Alpaca)" % o["symbol"])
    save(STATE, st)
def write_portfolio(today):
    # Trades share one budget: cash = budget minus what today's placed buys cost, positions at cost.
    placed = [r for r in todays(today) if r["status"] == "placed"]
    pos = [{"symbol": r["symbol"], "shares": float(r["qty"]),
            "lots": [{"shares": float(r["qty"]), "cost": float(r["qty"]) * r.get("entry", r["stop"])}]} for r in placed]
    save("trader/portfolio.json", {"cash": round(CFG["budget"] - sum(p["lots"][0]["cost"] for p in pos), 2), "positions": pos})
def breakouts(today, seen):
    # Fresh breakouts this bar, strongest volume first (volume_x = breakout bar volume vs the range bars' average).
    hits = []
    for sym in WATCH:
        if sym in seen: continue
        e = parse(skill(SK + "/trader-entry/entry.py", "check", sym, "--json")[1])
        if not e or e.get("status") != "triggered": continue
        seen.add(sym)
        if (e.get("minutes_since") or 0) > 10: log("%s: triggered at %s, too late to chase" % (sym, e["trigger"]["time"])); continue
        hits.append((e["trigger"].get("volume_x") or 0, sym))
    return sorted(hits, reverse=True)
def try_symbol(sym, today):
    sync_state(today)
    if sym in {r["symbol"] for r in todays(today)}: return
    if sum(r["status"] == "placed" for r in todays(today)) >= CFG["max_trades_per_day"]: return log("%s: SKIPPED, daily trade limit reached" % sym)
    write_portfolio(today)
    for f in ("trader/entry.json", "trader/plan.json", "trader/orders.json"):
        if os.path.exists(f): os.remove(f)  # never act on a stale plan
    steps = [[SK + "/trader-entry/entry.py", "check", sym, "--write"], [SK + "/trader-exit/exit.py", "plan", "--write"],
             [SK + "/trader-budget/size.py", "--write"], [SK + "/trader-risk/check.py", "--json"]]
    for s in steps:
        rc, out = skill(*s)
        if rc and "check.py" not in s[0]: return log("%s: no trade, %s said: %s" % (sym, s[0].split("/")[-2], out.strip()[-200:]))
    v = parse(out)
    if not v or not v.get("pass") or v.get("block"):
        why = "; ".join(str(x) for r in (v or {}).get("results", []) for x in (r.get("reasons") or []))
        return log("%s: BLOCKED by risk check: %s" % (sym, why or out.strip()[-200:]))
    o = load("trader/orders.json", {})["orders"][0]; p = o["plan"]
    if p["max_loss"] < 0.25 * CFG["max_loss_per_trade_usd"] and o["qty"] * p["entry"] < 0.25 * CFG["max_order_usd"]:  # leftover budget only buys a crumb; keep the slot
        return log("%s: SKIPPED, budget left only allows %s share(s) (max loss $%s)" % (sym, o["qty"], p["max_loss"]))
    body = {"symbol": o["symbol"], "qty": o["qty"], "side": "buy", "type": "market", "time_in_force": "day",
            "order_class": "bracket", "take_profit": {"limit_price": o["take_profit_limit_price"]},
            "stop_loss": {"stop_price": o["stop_loss_stop_price"]},
            "client_order_id": "bot-%s-%s" % (today, sym)}  # Alpaca refuses a second order with the same id: no duplicates
    try: status, oid = "placed", api("POST", "/orders", body).get("id")
    except urllib.error.HTTPError as err: status, oid = "failed", err.read().decode()[:200]
    st = load(STATE, {"orders": []})
    st["orders"].append({"at": now().isoformat(), "date": today, "symbol": sym, "side": "buy", "qty": o["qty"], "kind": "entry",
                         "max_loss": p["max_loss"], "stop": p["stop"], "entry": p["entry"], "status": status, "broker_order_id": oid,
                         "reply": "standing approval: paper auto-trader"})
    save(STATE, st)
    log("%s: %s BUY %s @ ~%s  stop %s  target %s  max loss $%s  (%s)" % (sym, status.upper(), o["qty"], p["entry"],
        p["stop"], p["target"], p["max_loss"], oid))
def run():
    clock = api("GET", "/clock"); today = now().date().isoformat()
    if not clock.get("is_open") and clock.get("next_open", "")[:10] != today: return log("market closed today; nothing to do")
    stop_at = now().replace(hour=11, minute=0, second=0, microsecond=0)
    log("bot started: watching %d stocks for opening-range breakouts until 11:00 ET" % len(WATCH))
    sync_state(today)
    b, hw, floor = prop_status()
    log("prop $50k: balance $%.2f, high-water $%.2f, drawdown floor $%.2f (room $%.2f)" % (b, hw, floor, b - floor))
    if b - floor < CFG["max_loss_per_trade_usd"]: return log("prop: too close to the drawdown floor; no new trades today")
    seen = {r["symbol"] for r in todays(today)}
    while now() < stop_at:
        n = now(); wait = (5 - n.minute % 5) * 60 - n.second + 20  # just after each 5-minute bar closes
        if n.hour * 60 + n.minute >= 9 * 60 + 50:
            sync_state(today); seen |= {r["symbol"] for r in todays(today)}
            for vx, sym in breakouts(today, seen):
                if sum(r["status"] == "placed" for r in todays(today)) >= CFG["max_trades_per_day"]:
                    log("%s: SKIPPED, ranked lower (volume %.1fx); daily trade limit reached" % (sym, vx)); continue
                log("%s: breakout, volume %.1fx" % (sym, vx)); try_symbol(sym, today)
            if sum(r["status"] == "placed" for r in todays(today)) >= CFG["max_trades_per_day"]: return log("max trades for today reached; done")
        time.sleep(max(30, wait))
    log("entry window closed (11:00 ET); Alpaca's stop/target orders run until flatten at 15:50 ET")
def flatten():
    res = api("DELETE", "/positions?cancel_orders=true")
    log("flatten: closed %d position(s), cancelled open orders" % len(res or []))
def report():
    start = now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    orders = api("GET", "/orders?status=all&nested=true&limit=100&after=" + urllib.parse.quote(start))
    acct = api("GET", "/account"); pos = api("GET", "/positions")
    print("Account equity $%s (cash $%s). Open positions: %s" % (acct["equity"], acct["cash"],
          ", ".join("%s %s sh, P/L $%s" % (p["symbol"], p["qty"], p["unrealized_pl"]) for p in pos) or "none"))
    b, hw, floor = prop_status()
    print("Prop $50k (sim): balance $%.2f (P/L %+.2f of the $%d target), high-water $%.2f, drawdown floor $%.2f, room $%.2f"
          % (b, b - PROP["size"], PROP["profit_target"], hw, floor, b - floor))
    for o in orders:
        for x in [o] + (o.get("legs") or []):
            print("  %s %s %s %s  status=%s  filled %s @ %s  %s" % (x["symbol"], x["side"], x["qty"], x["type"],
                  x["status"], x.get("filled_qty"), x.get("filled_avg_price"), (x.get("filled_at") or "")[11:16]))
    if not orders: print("  no orders today")
    lines = [l for l in open("trader/bot.log") if l.startswith(now().date().isoformat())] if os.path.exists("trader/bot.log") else []
    print("\nBot log:\n" + ("".join(lines) or "  (nothing today)"))
if __name__ == "__main__":
    os.makedirs(HOME + "/trader/state", exist_ok=True); os.chdir(HOME); save("trader/config.json", CFG)
    {"run": run, "flatten": flatten, "report": report}[(sys.argv + ["report"])[1]]()
