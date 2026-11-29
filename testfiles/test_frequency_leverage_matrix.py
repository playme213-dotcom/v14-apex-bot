import json

with open('/home/local-ai/v21/STRATEGY_RESULTS/TRADE_FREQUENCY_SPECTRUM_1YEAR_RESULTS.json') as f:
    freq_data = json.load(f)

with open('/home/local-ai/v21/STRATEGY_RESULTS/CONFIDENCE_BASE_LEVERAGE_1YEAR_RESULTS.json') as f:
    lev_data = json.load(f)

print("=== TRADE FREQUENCY SPECTRUM (1-YEAR DATA) ===")
for r in freq_data:
    print(f"{r['worker']:58} | {r['trades']:3} tr ({r['trades_per_month']:4.1f}/mo) | WR: {r['win_rate']:5.2f}% | PnL: +${r['net_pnl']:8.2f} | PF: {r['pf']:5.3f} | DD: {r['max_dd']:6.2f}% | Calmar: {r['calmar']:5.2f}")

print("\n=== CONFIDENCE BASE LEVERAGE SPECTRUM (1-YEAR DATA) ===")
for r in lev_data:
    print(f"{r['worker']:60} | WR: {r['win_rate']:5.2f}% | PnL: +${r['net_pnl']:8.2f} ({r['return_pct']:+6.2f}%) | PF: {r['pf']:5.3f} | DD: {r['max_dd']:6.2f}% | Calmar: {r['calmar']:5.2f}")
