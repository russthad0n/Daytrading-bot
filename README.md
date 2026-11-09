# Daytrading-bot

A **paper-trading** bot (practice money only) that trades opening-range breakouts on US stocks through an Alpaca paper account. It uses the [day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) scripts (pinned to commit `3d0f4ef`) to find, plan, size and risk-check each trade.

Not financial advice. Most people who day trade lose money.

## How a day works (Regina time / New York time)

| Regina | New York | What happens |
|---|---|---|
| 8:17 AM | 9:17 AM | `bot.py run` starts and waits for the open |
| 8:30–8:45 AM | 9:30–9:45 AM | The 15-minute opening range forms |
| 8:50–10:00 AM | 9:50–11:00 AM | Every 5 minutes it checks the watchlist. On a breakout: exit plan → sizing → risk check → bracket order (stop loss + take profit) at Alpaca |
| 10:53 AM | 11:53 AM | Wake-up report in Claude |
| 2:49 PM | 3:49 PM | `bot.py flatten` closes everything; the day's report is saved to `logs/` |

## Limits (in `bot.py`, `CFG`)

- $10,000 budget shared by the day's trades (10% kept as a cash buffer), $100 max loss per trade, $300 max risk per day, $7,500 max per order, 3 trades per day
- When more breakouts fire than trades are left, it takes the ones with the heaviest breakout volume and logs the ones it skipped
- Long only: no shorting, margin or options
- No chasing: skips breakouts noticed more than 10 minutes late
- Take profit at 2× the risk; stop at the middle of the opening range
- Only talks to `paper-api.alpaca.markets`; it refuses any other endpoint

## Files

- `bot.py` — the bot: `python3 bot.py run | flatten | report`
- `setup.sh` — on a fresh cloud machine: installs the skills (pinned) and copies `bot.py` to `/root/autotrader/` (same text as the Claude environment's setup script)
- `logs/` — one file per trading day

## Keys

Alpaca paper keys are stored as a network secret in the Claude cloud environment and added to requests by its proxy. They are never in this repo.
