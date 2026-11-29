import json

with open('/home/local-ai/v21/STRATEGY_RESULTS/INDIVIDUAL_12_STRATEGIES_1YEAR_RANKING.json') as f:
    ranked = json.load(f)

print("=== ALL 12 AUDITED STRATEGIES OVER 1-YEAR CONTINUOUS DATA ===")
positive_strats = []
for s in ranked:
    pnl = s['net_pnl']
    print(f"{s['name']:30} | Net PnL: ${pnl:+8.2f} | PF: {s['pf']:5.3f} | WR: {s['win_rate']:5.2f}% | DD: {s['max_dd']:6.2f}%")
    if pnl > 0:
        positive_strats.append(s)

print(f"\nTotal Positive Return Strategies: {len(positive_strats)} of {len(ranked)}")
print("\n=== THE POSITIVE RETURN COHORT ===")
for p in positive_strats:
    print(f"  * {p['name']}: PnL = +${p['net_pnl']:.2f} | WR = {p['win_rate']}% | PF = {p['pf']} | DD = {p['max_dd']}%")

# Let's inspect category rankings among strictly positive strategies:
print("\n--- POSITIVE RETURN: TOP BY WIN RATE (WR) ---")
by_wr = sorted(positive_strats, key=lambda x: x['win_rate'], reverse=True)
for i, x in enumerate(by_wr[:4], 1):
    print(f"  {i}. {x['name']}: WR = {x['win_rate']}% (PnL: +${x['net_pnl']:.2f}, PF: {x['pf']}, DD: {x['max_dd']}%)")

print("\n--- POSITIVE RETURN: TOP BY PROFIT RATIO (PR / PF) ---")
by_pf = sorted(positive_strats, key=lambda x: x['pf'], reverse=True)
for i, x in enumerate(by_pf[:4], 1):
    print(f"  {i}. {x['name']}: PF = {x['pf']} (PnL: +${x['net_pnl']:.2f}, WR: {x['win_rate']}%, DD: {x['max_dd']}%)")

print("\n--- POSITIVE RETURN: TOP BY LOWEST DRAWDOWN (DD) ---")
by_dd = sorted(positive_strats, key=lambda x: abs(x['max_dd']))
for i, x in enumerate(by_dd[:4], 1):
    print(f"  {i}. {x['name']}: DD = {x['max_dd']}% (PnL: +${x['net_pnl']:.2f}, WR: {x['win_rate']}%, PF: {x['pf']})")
