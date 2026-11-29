import json

with open('/home/local-ai/v21/STRATEGY_RESULTS/TOP4_CATEGORY_SWARM_ALIGNED_1YEAR_RESULTS.json') as f:
    res = json.load(f)

for r in res:
    print('====================================')
    print(r['worker'])
    print('Category:', r['category'])
    print('Active Strats:', len(r['strategies_active']))
    print(f"Trades: {r['trades']} ({r['trades_per_month']}/mo) | Overrides: {r['overrides']} | WR: {r['win_rate']}% | PnL: ${r['net_pnl']} ({r['return_pct']}%) | PF: {r['pf']} | Max DD: {r['max_dd']}% | Calmar: {r['calmar']}")
    print('Strategy distribution:', r['strat_distribution'])
