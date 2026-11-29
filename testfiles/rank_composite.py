import json

with open('/home/local-ai/v21/STRATEGY_RESULTS/INDIVIDUAL_12_STRATEGIES_1YEAR_RANKING.json') as f:
    ranked = json.load(f)

for s in ranked:
    # Composite Quality Score: WinRate * ProfitFactor / abs(Drawdown)
    s['composite_score'] = round((s['win_rate'] * s['pf']) / abs(s['max_dd']), 3)

ranked.sort(key=lambda x: x['composite_score'], reverse=True)
print('=== COMPOSITE EXCELLENCE RANKING (1-YEAR) ===')
for i, s in enumerate(ranked, 1):
    print(f"{i:2}. {s['name']:28} | Quality Score: {s['composite_score']:6.2f} | WR: {s['win_rate']:5.2f}% | PF: {s['pf']:5.3f} | DD: {s['max_dd']:6.2f}% | PnL: +${s['net_pnl']:8.2f}")
