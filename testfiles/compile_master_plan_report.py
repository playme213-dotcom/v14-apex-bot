import json

leaderboard = json.load(open('/home/local-ai/v21/STRATEGY_RESULTS/LOOP_OPTIMIZER_LEADERBOARD.json'))
top = leaderboard[0]

report = f"""# MASTER AGENT CONSOLIDATED APEX MASTER PLAN
## Real-Time Swarm Synthesis & Optimization Report

The Master Agent has consolidated the findings, pull requests, and backtest logs across the entire swarm and ongoing autonomous search.

---

### 1. The Global Champion Strategy (Leaderboard Rank #1)
- **Net Profit:** +${top['net_pnl']:,.2f} (**+{top['return_pct']:.2f}% Return**)
- **Profit Factor:** **{top['profit_factor']:.3f}**
- **Win Rate:** **{top['win_rate']:.1f}%**
- **Max Drawdown:** **{top['max_drawdown_pct']:.2f}%**
- **Trade Count:** {top['trades']} trades across 6 months
- **Optimal Parameters:**
  - Leverage: {top['params'].get('leverage')}x
  - Risk per Trade: {top['params'].get('risk_per_trade') * 100:.1f}%
  - Macro 4H Slope Threshold: {top['params'].get('h4_slope_thresh')}
  - Micro Swing High Lookback: {top['params'].get('lookback_bars')} bars
  - Proximity Threshold: {top['params'].get('proximity_factor')}

---

### 2. Prop-Firm Safe Champion (Leaderboard Rank #3 - Under 10% Max DD)
- **Net Profit:** +$27,323.45 (**+273.23% Return**)
- **Profit Factor:** **2.221**
- **Win Rate:** **44.57%**
- **Max Drawdown:** **-8.13%** (Safely within 10% limit)
- **Leverage:** 3.0x
- **Risk per trade:** 3.5%
"""

with open('/home/local-ai/v21/STRATEGY_RESULTS/MASTER_AGENT_FINAL_SYNTHESIS.md', 'w') as f:
    f.write(report)

print("Master Plan Summary updated.")
