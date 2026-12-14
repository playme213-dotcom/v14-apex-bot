#!/usr/bin/env bash
# Company-level monitoring for V14 Apex sub-market sniper (paper/dry run)
# Run on Vultr: ./monitor_sub_market.sh
set -e

SERVER_DIR="/root/v14-bot"
LOG="$SERVER_DIR/sim/logs/portfolio_engine.log"
STATE="$SERVER_DIR/live/strategy_pool/sub_market_slots.json"

echo "============================================================"
echo "  V14 SUB-MARKET MONITOR  $(date -u '+%Y-%m-%d %H:%M UTC')"
echo "============================================================"

# Process health
echo ""
echo "--- PROCESS ---"
if pgrep -f "slot_engine.py" >/dev/null 2>&1; then
    echo "  ✅ slot_engine.py RUNNING"
    ps -o pid,etime,%cpu,%mem,cmd -p $(pgrep -f "slot_engine.py" | head -1) 2>/dev/null | grep -v CMD
else
    echo "  ❌ slot_engine.py NOT RUNNING"
fi

if tmux has-session -t v14bot 2>/dev/null; then
    echo "  ✅ tmux v14bot session active"
else
    echo "  ❌ tmux v14bot session MISSING"
fi

# Sub state
echo ""
echo "--- SUB-MARKET POSITIONS ---"
python3 -c "
import json
try:
    d=json.load(open('$STATE'))
    slots=[v for v in d['slots'].values() if v.get('status')=='open']
    print(f'  Open sub slots: {len(slots)}')
    total=0.0
    for s in slots:
        entry=s.get('entry_price',0); sl=s.get('sl_price',0); tp=s.get('tp_price',0)
        rsi=s.get('entry_rsi',0); strat=s.get('strategy','?')
        notional=s.get('notional',0)
        total+=notional
        print(f'  {s[\"market\"]}: entry=\${entry} SL=\${sl} TP=\${tp} notional=\${notional} RSI={rsi} strat={strat}')
    print(f'  Total notional: \$%.2f' % total)
    cap=17500.0
    if total > cap:
        print(f'  ⚠️  OVER CAP: \${total:.2f} > \${cap:.2f} ({(total/cap*100):.0f}%)')
    else:
        print(f'  ✅ Under cap: \${total:.2f} / \${cap:.2f}')
except Exception as e:
    print(f'  ❌ Could not read state: {e}')
"

# Recent errors
echo ""
echo "--- ERRORS (last 10) ---"
grep -i 'ERROR\|Traceback\|TypeError\|NameError' "$LOG" 2>/dev/null | tail -10 || echo "  (none)"

# Sub activity (last 15)
echo ""
echo "--- SUB ACTIVITY (last 15) ---"
grep -i 'SUB CAP\|SUB CANDIDATE\|SUB OPEN\|RSI floor\|oversold\|cap reached\|sniper loop error' "$LOG" 2>/dev/null | tail -15 || echo "  (none)"

# Cap status
echo ""
echo "--- CAP STATUS ---"
grep 'sub notional\|cap reached' "$LOG" 2>/dev/null | tail -5 || echo "  (none)"

echo ""
echo "============================================================"
echo "  END OF REPORT"
echo "============================================================"
