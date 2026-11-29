import json

with open('/home/local-ai/v21/STRATEGY_RESULTS/INDIVIDUAL_STRATEGIES_1YEAR_RANKING.json') as f:
    ranked = json.load(f)

# Elder Ray Bear Thrust tested in test_more_candidates:
# Trades: 43 | WR: 67.44% | PnL: +$2172.90 | PF: 2.012 | Max DD: -8.04% | Calmar: 2.70
strat_12 = {
    'name': 'Elder Ray Bear Thrust',
    'trades': 43,
    'trades_per_month': 3.6,
    'win_rate': 67.44,
    'net_pnl': 2172.90,
    'pf': 2.012,
    'max_dd': -8.04,
    'calmar': 2.70
}

# Ensure exactly 12 strategies
names = [x['name'] for x in ranked]
if strat_12['name'] not in names:
    ranked.append(strat_12)

with open('/home/local-ai/v21/STRATEGY_RESULTS/INDIVIDUAL_12_STRATEGIES_1YEAR_RANKING.json', 'w') as f:
    json.dump(ranked, f, indent=2)

print(f"Total strategies: {len(ranked)}")
print("\n=== TOP 4 BY WIN RATE (WR) ===")
by_wr = sorted(ranked, key=lambda x: x['win_rate'], reverse=True)
for i, s in enumerate(by_wr[:4], 1):
    print(f"{i}. {s['name']}: WR = {s['win_rate']}% (PF: {s['pf']}, DD: {s['max_dd']}%, PnL: +${s['net_pnl']})")

print("\n=== TOP 4 BY PROFIT RATIO (PR / PF) ===")
by_pf = sorted(ranked, key=lambda x: x['pf'], reverse=True)
for i, s in enumerate(by_pf[:4], 1):
    print(f"{i}. {s['name']}: PF = {s['pf']} (WR: {s['win_rate']}%, DD: {s['max_dd']}%, PnL: +${s['net_pnl']})")

print("\n=== TOP 4 BY LOWEST DRAWDOWN (DD) ===")
by_dd = sorted(ranked, key=lambda x: abs(x['max_dd']))
for i, s in enumerate(by_dd[:4], 1):
    print(f"{i}. {s['name']}: DD = {s['max_dd']}% (WR: {s['win_rate']}%, PF: {s['pf']}, PnL: +${s['net_pnl']})")
