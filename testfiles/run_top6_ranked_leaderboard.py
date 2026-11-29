import json

with open('/home/local-ai/v21/STRATEGY_RESULTS/TOP6_WORKERS_EXPANSION_1YEAR_RESULTS.json') as f:
    data = json.load(f)

print("=== PROGRESSIVE +1 STRATEGY EXPANSION LEADERBOARD (TOP 6 WORKERS) ===")
print(f"{'Worker':45} | {'Strats':6} | {'Trades':7} | {'Overrides':9} | {'Win Rate':8} | {'Net PnL':10} | {'PF':5} | {'Max DD':7} | {'Calmar':6}")
print("-" * 115)
for r in data:
    print(f"{r['worker']:45} | {r['strat_count']:6} | {r['trades']:3} ({r['trades_per_month']:3.1f}/m) | {r['overrides']:9} | {r['win_rate']:7.2f}% | +${r['net_pnl']:8.2f} | {r['pf']:5.3f} | {r['max_dd']:6.2f}% | {r['calmar']:5.2f}")
