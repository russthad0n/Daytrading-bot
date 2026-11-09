[ -f daytrading-bot/bot.py ] && mkdir -p /root/autotrader && cp daytrading-bot/bot.py /root/autotrader/bot.py || true
cd /root
[ -d day-trader-skill ] || { git clone -q https://github.com/Jakeschincariol/day-trader-skill.git && git -C day-trader-skill checkout -q 3d0f4ef; } || true
mkdir -p .claude/skills autotrader && cp -r day-trader-skill/trader-* .claude/skills/ 2>/dev/null || true
