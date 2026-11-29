import time
import numpy as np
import pandas as pd
from optimize_microstructure import (
    n, timestamps_min, opens, highs, lows, closes, volumes,
    vol_ratios, vwap_pos, upper_wicks, rolling_high20, rolling_high30,
    arr_5m_stoch_k, arr_5m_stoch_d, bar_deltas, macro_bear,
    simulate_engine
)

print("\n--- Tuning TC_BBD: Close below Climax Low + Delta Confirmation ---")
for vr in [2.0, 2.5, 3.0]:
    for vpos in [0.55, 0.60, 0.65]:
        sig = np.zeros(n, dtype=bool)
        for t in range(50, n - 1):
            if macro_bear[t] and arr_5m_stoch_k[t] <= arr_5m_stoch_d[t]:
                for prev in [t-1, t-2]:
                    if vol_ratios[prev] >= vr and vwap_pos[prev] >= vpos and upper_wicks[prev] >= 0.25:
                        if highs[prev] >= rolling_high20[prev] * 0.998:
                            # Strict Bid Depletion: close breaks below climax low, and delta is negative
                            if closes[t] < lows[prev] and bar_deltas[t] < 0:
                                sig[t] = True
                                break
        r = simulate_engine(sig, leverage=5.0, risk_pct=0.03, atr_mult=1.1, tp1_r=1.8, tp2_r=3.2, be_r=0.85, cooldown_mins=60)
        print(f"VR={vr} VPos={vpos} -> Trades: {r['trades']} WR: {r['win_rate']}% PF: {r['profit_factor']} Net: ${r['net_pnl']} MaxDD: {r['max_drawdown']}%")

print("\n--- Tuning IA_TBF: Close below Absorption Low + Delta Confirmation ---")
for abs_z in [1.6, 2.0, 2.4]:
    for tc in [1.2, 1.5]:
        sig = np.zeros(n, dtype=bool)
        for t in range(50, n - 1):
            if macro_bear[t] and arr_5m_stoch_k[t] <= arr_5m_stoch_d[t]:
                for prev in [t-1, t-2]:
                    if vol_ratios[prev] >= 1.4 and highs[prev] >= rolling_high30[prev] * 0.998:
                        if vwap_pos[prev] >= 0.52 and upper_wicks[prev] >= 0.20:
                            if closes[t] < lows[prev] and bar_deltas[t] < 0:
                                sig[t] = True
                                break
        r = simulate_engine(sig, leverage=5.0, risk_pct=0.03, atr_mult=1.1, tp1_r=1.8, tp2_r=3.2, be_r=0.85, cooldown_mins=60)
        print(f"AbsZ={abs_z} TC={tc} -> Trades: {r['trades']} WR: {r['win_rate']}% PF: {r['profit_factor']} Net: ${r['net_pnl']} MaxDD: {r['max_drawdown']}%")
        break # quick check

