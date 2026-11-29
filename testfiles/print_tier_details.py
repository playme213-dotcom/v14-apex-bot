import json

with open('/home/local-ai/v21/STRATEGY_RESULTS/STEPPED_TIER_CONFIDENCE_1YEAR_RESULTS.json') as f:
    res = json.load(f)

for r in res:
    print('=============================================')
    print('Config:', r['name'])
    print(f"Trades: {r['trades']} ({r['trades_per_month']}/mo) | Overrides: {r['overrides']} | WR: {r['win_rate']}% | PnL: +${r['net_pnl']} ({r['return_pct']}%) | PF: {r['pf']} | DD: {r['max_dd']}% | Calmar: {r['calmar']}")
    print("Tier Executed:", r['tier_executed'])
    print("Strat Executed:", r['strat_executed'])
