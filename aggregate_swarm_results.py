import json
import os

trend_path = '/home/local-ai/Desktop/vultr/testresult/SWARM_TREND_RESULTS.json'
mean_rev_path = '/home/local-ai/Desktop/vultr/testresult/SWARM_MEAN_REV_RESULTS.json'
volume_path = '/home/local-ai/Desktop/vultr/testresult/SWARM_VOLUME_FLOW_RESULTS.json'
ensemble_path = '/home/local-ai/Desktop/vultr/testresult/SWARM_ENSEMBLE_RESULTS.json'
breakout_path = '/home/local-ai/Desktop/vultr/testresult/SWARM_BREAKOUT_RESULTS.json'

entries = []

# Trend
try:
    with open(trend_path) as f:
        data = json.load(f)
        for k, v in data.get('results', {}).items():
            entries.append({
                'category': 'Trend Following',
                'strategy': k,
                'win_rate': v.get('win_rate'),
                'profit_factor': v.get('pf'),
                'net_pnl': v.get('net_pnl'),
                'return_pct': v.get('return_pct'),
                'max_dd': v.get('max_dd'),
                'trades': v.get('trades'),
                'calmar': v.get('calmar')
            })
except Exception as e:
    print('Trend load error:', e)

# Mean Rev
try:
    with open(mean_rev_path) as f:
        data = json.load(f)
        for item in data.get('results', []):
            m = item.get('metrics', {})
            entries.append({
                'category': 'Mean Reversion & Oscillators',
                'strategy': item.get('name'),
                'win_rate': m.get('win_rate'),
                'profit_factor': m.get('profit_factor'),
                'net_pnl': m.get('net_pnl'),
                'return_pct': m.get('return_pct'),
                'max_dd': m.get('max_drawdown_pct'),
                'trades': m.get('trades'),
                'calmar': round(m.get('return_pct', 0) / abs(m.get('max_drawdown_pct', -1)), 2) if m.get('max_drawdown_pct') else 0
            })
except Exception as e:
    print('Mean Rev load error:', e)

# Volume Flow
try:
    with open(volume_path) as f:
        data = json.load(f)
        for item in data.get('results', []):
            entries.append({
                'category': 'Volume Flow & Order Flow',
                'strategy': item.get('strategy_name'),
                'win_rate': item.get('win_rate'),
                'profit_factor': item.get('profit_factor'),
                'net_pnl': item.get('net_pnl'),
                'return_pct': item.get('return_pct'),
                'max_dd': item.get('max_drawdown'),
                'trades': item.get('trades'),
                'calmar': item.get('calmar_ratio')
            })
except Exception as e:
    print('Volume load error:', e)

# Breakout
try:
    with open(breakout_path) as f:
        data = json.load(f)
        for k, v in data.get('individual_strategies', {}).items():
            entries.append({
                'category': 'Breakout & Volatility',
                'strategy': f"{k} (3.0x)",
                'win_rate': v.get('win_rate'),
                'profit_factor': v.get('pf'),
                'net_pnl': v.get('net_pnl'),
                'return_pct': v.get('return_pct'),
                'max_dd': v.get('max_dd'),
                'trades': v.get('trades'),
                'calmar': v.get('calmar')
            })
        for k, v in data.get('ensembles_and_confluences', {}).items():
            entries.append({
                'category': 'Breakout & Volatility Ensemble',
                'strategy': f"{k} (3.0x)",
                'win_rate': v.get('win_rate'),
                'profit_factor': v.get('pf'),
                'net_pnl': v.get('net_pnl'),
                'return_pct': v.get('return_pct'),
                'max_dd': v.get('max_dd'),
                'trades': v.get('trades'),
                'calmar': v.get('calmar')
            })
except Exception as e:
    print('Breakout load error:', e)

# Ensemble
try:
    with open(ensemble_path) as f:
        data = json.load(f)
        for item in data:
            entries.append({
                'category': 'Ensemble & Advanced Execution',
                'strategy': item.get('worker'),
                'win_rate': item.get('win_rate'),
                'profit_factor': item.get('pf'),
                'net_pnl': item.get('net_pnl'),
                'return_pct': item.get('return_pct'),
                'max_dd': item.get('max_dd'),
                'trades': item.get('trades'),
                'calmar': item.get('calmar')
            })
except Exception as e:
    print('Ensemble load error:', e)

print(f"Total strategies aggregated: {len(entries)}")

# Save master aggregated json
json_out = '/home/local-ai/Desktop/vultr/testresult/MASTER_1YEAR_SWARM_LEADERBOARD.json'
with open(json_out, 'w') as f:
    json.dump(entries, f, indent=2)

# Build comprehensive Markdown Report
md_out = '/home/local-ai/Desktop/vultr/testresult/MASTER_1YEAR_SWARM_LEADERBOARD.md'

sorted_by_pf = sorted([e for e in entries if e.get('profit_factor') is not None], key=lambda x: x['profit_factor'], reverse=True)
sorted_by_pnl = sorted([e for e in entries if e.get('net_pnl') is not None], key=lambda x: x['net_pnl'], reverse=True)

lines = []
lines.append("# 🏆 Master 1-Year Multi-Strategy Swarm Benchmark Leaderboard")
lines.append("")
lines.append("**Dataset**: `SOL_USDT_1m_1year.csv` (Gate.io SOL/USDT Futures | 524,161 1m Bars | Continuous 1-Year)")  
lines.append("**Execution**: Full Autonomous 5-Worker Swarm (`trend-worker`, `mean-rev-worker`, `breakout-worker`, `volume-flow-worker`, `ensemble-worker`)")
lines.append(f"**Total Tested Strategies & Variants**: {len(entries)}")
lines.append("")
lines.append("---")
lines.append("")
lines.append("## 🥇 Top 10 Strategies by Profit Factor (Quality & Risk-Adjusted Edge)")
lines.append("")
lines.append("| Rank | Strategy | Category | Profit Factor | Win Rate | Net PnL ($) | Return (%) | Max DD (%) | Trades |")
lines.append("| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |")
for i, s in enumerate(sorted_by_pf[:10], 1):
    lines.append(f"| {i} | **{s['strategy']}** | {s['category']} | **{s['profit_factor']:.3f}** | {s['win_rate']:.1f}% | +${s['net_pnl']:,.2f} | +{s['return_pct']:.1f}% | {s['max_dd']:.2f}% | {s['trades']} |")

lines.append("")
lines.append("## 💰 Top 10 Strategies by Net Profit (Absolute Capital Growth)")
lines.append("")
lines.append("| Rank | Strategy | Category | Net PnL ($) | Return (%) | Profit Factor | Win Rate | Max DD (%) | Trades |")
lines.append("| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |")
for i, s in enumerate(sorted_by_pnl[:10], 1):
    lines.append(f"| {i} | **{s['strategy']}** | {s['category']} | **+${s['net_pnl']:,.2f}** | **+{s['return_pct']:.1f}%** | {s['profit_factor']:.3f} | {s['win_rate']:.1f}% | {s['max_dd']:.2f}% | {s['trades']} |")

lines.append("")
lines.append("---")
lines.append("")
lines.append("## 📊 Comprehensive Category-by-Category Results")
lines.append("")

categories = [
    'Ensemble & Advanced Execution',
    'Trend Following',
    'Mean Reversion & Oscillators',
    'Volume Flow & Order Flow',
    'Breakout & Volatility'
]

for cat in categories:
    cat_entries = [e for e in entries if e['category'] == cat or (cat == 'Breakout & Volatility' and 'Breakout' in e['category'])]
    cat_sorted = sorted(cat_entries, key=lambda x: (x.get('profit_factor') or 0), reverse=True)
    lines.append(f"### {cat} ({len(cat_sorted)} Strategies)")
    lines.append("")
    lines.append("| Strategy | Profit Factor | Win Rate | Net PnL ($) | Return (%) | Max DD (%) | Trades | Calmar |")
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    for s in cat_sorted:
        pf_str = f"{s['profit_factor']:.3f}" if s.get('profit_factor') is not None else "N/A"
        wr_str = f"{s['win_rate']:.1f}%" if s.get('win_rate') is not None else "N/A"
        pnl_str = f"+${s['net_pnl']:,.2f}" if (s.get('net_pnl') or 0) >= 0 else f"-${abs(s['net_pnl']):,.2f}"
        ret_str = f"+{s['return_pct']:.1f}%" if (s.get('return_pct') or 0) >= 0 else f"{s['return_pct']:.1f}%"
        dd_str = f"{s['max_dd']:.2f}%" if s.get('max_dd') is not None else "N/A"
        cal_str = f"{s['calmar']:.2f}" if s.get('calmar') is not None else "N/A"
        lines.append(f"| {s['strategy']} | **{pf_str}** | {wr_str} | {pnl_str} | {ret_str} | {dd_str} | {s.get('trades', 'N/A')} | {cal_str} |")
    lines.append("")

lines.append("---")
lines.append("")
lines.append("## 🧠 Swarm Insights & Architecture Takeaways")
lines.append("")
lines.append("1. **Short-Only Edge in Crypto Derivatives**: Across all 5 categories, directional Short-Only strategies dramatically outperformed dual-direction models. SOL's macro bear flushes generate rapid, high-expectancy returns with minimal slippage.")
lines.append("2. **Pyramiding & Dynamic Tiered Leverage Multipliers**: The `Ensemble: Pyramiding Scale-In` achieved **3.383 PF** and **+$38,311.49** (+383.11%), demonstrating that scaling into profitable trend runners while keeping initial risk tight produces superior Calmar ratios (>22.7).")
lines.append("3. **Active Trade Overrides**: The `Ensemble: Active Trade Override` achieved **+$40,365.85** (+403.66%) with **3.193 PF**, confirming that allowing stronger confluence signals (+15 delta score) to replace weaker active trades increases win rate from 56.6% to 58.6% and captures greater trend velocity.")
lines.append("4. **Mean Reversion Overbought Protection**: BB %B Upper Breach (`%B >= 1.00`) generated a **3.001 PF** with a **66.67% win rate** and only **-10.50% max drawdown**, serving as an ultra-high precision sniper entry during blow-off tops.")
lines.append("5. **Breakout Champion**: In the volatility & breakout division, `Squeeze Momentum` stood out as the undisputed champion with **59.22% win rate**, **1.301 PF**, and **+$8,383.81** net return with a tiny **-15.49% max drawdown**.")
lines.append("6. **Volume Flow Filtering**: Volume Flow Grand Confluence (+113.31% return, 1.497 PF at 1.0x) and VWAS spread contraction (53.85% win rate) prove that institutional order-flow confirmation eliminates chop during consolidations.")

with open(md_out, 'w') as f:
    f.write('\n'.join(lines))

print(f"Generated {md_out} successfully.")
