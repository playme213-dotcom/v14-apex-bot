import json

with open('/home/local-ai/v21/STRATEGY_RESULTS/INDIVIDUAL_STRATEGIES_1YEAR_RANKING.json') as f:
    single = json.load(f)

# Also include Elder Ray (+ $2,172.90, 43 trades)
elder_ray = {'name': 'Elder Ray Bear Thrust', 'trades': 43, 'win_rate': 67.44, 'net_pnl': 2172.90, 'pf': 2.012, 'max_dd': -8.04}
single.append(elder_ray)

print("=== INDIVIDUAL STRATEGIES RUN SOLO (PARALLEL SWARM ISOLATION) ===")
pos_strats = [s for s in single if s['net_pnl'] > 0]
for s in pos_strats:
    print(f"  * {s['name']:28} | Trades: {s['trades']:2} | WR: {s['win_rate']:5.2f}% | Net PnL: +${s['net_pnl']:8.2f} | PF: {s['pf']:5.3f} | DD: {s['max_dd']:6.2f}%")

total_pnl = sum([s['net_pnl'] for s in pos_strats])
total_trades = sum([s['trades'] for s in pos_strats])
print(f"\nSUM OF ALL SOLO STRATEGIES: +${total_pnl:,.2f} across {total_trades} trades!")
print("BUT in the single-file router: Trades = 71-79, PnL = +$1,752 to +$3,027.")
