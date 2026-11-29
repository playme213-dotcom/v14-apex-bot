import time
import numpy as np
import pandas as pd
from optimize_microstructure import (
    n, timestamps_min, opens, highs, lows, closes, volumes,
    vol_ratios, vwap_pos, upper_wicks, rolling_high20, rolling_high30,
    arr_5m_stoch_k, arr_5m_stoch_d, bar_deltas, cvd_30, macro_bear,
    vwaps_24h, abs_zscore, tc_ratios, arr_1h_atr,
    simulate_engine
)

# Rolling 24h VWAP upper deviation band (+1.5 std)
rolling_var = pd.Series((closes - vwaps_24h)**2 * volumes).rolling(1440, min_periods=60).sum() / (pd.Series(volumes).rolling(1440, min_periods=60).sum() + 1e-9)
vwap_std = np.sqrt(np.maximum(rolling_var.values, 1e-4))
vwap_upper_1_5 = vwaps_24h + 1.5 * vwap_std
vwap_upper_1_0 = vwaps_24h + 1.0 * vwap_std

print("\n--- Testing TC_BBD with CVD Divergence Confluence ---")
# Climax happens while CVD is diverging (phantom buying climax)
for vr in [1.8, 2.2]:
    for cvd_filter in [True, False]:
        sig_tc = np.zeros(n, dtype=bool)
        for t in range(50, n - 1):
            if macro_bear[t] and arr_5m_stoch_k[t] <= arr_5m_stoch_d[t]:
                for prev in [t-1, t-2]:
                    if vol_ratios[prev] >= vr and vwap_pos[prev] >= 0.55 and upper_wicks[prev] >= 0.25:
                        if cvd_filter:
                            # CVD divergence: price high but CVD lower than 20-bar max
                            if cvd_30[prev] < np.max(cvd_30[max(0, prev-20):prev]) * 0.8:
                                if lows[t] < lows[prev] and closes[t] < opens[t]:
                                    sig_tc[t] = True
                                    break
                        else:
                            if lows[t] < lows[prev] and closes[t] < opens[t]:
                                sig_tc[t] = True
                                break
        res = simulate_engine(sig_tc, leverage=5.0, risk_pct=0.03, atr_mult=1.3, tp1_r=1.8, tp2_r=3.2, be_r=0.85, cooldown_mins=60)
        print(f"TC_BBD | VR={vr} CVD_Filter={cvd_filter} -> Trades: {res['trades']} WR: {res['win_rate']}% PF: {res['profit_factor']} Net: ${res['net_pnl']} MaxDD: {res['max_drawdown']}%")

print("\n--- Testing IA_TBF with VWAP Upper Band Rejection ---")
for abs_z in [1.5, 1.8, 2.0]:
    for band_dist in [0.995, 1.0]: # near or above 24h VWAP
        sig_ia = np.zeros(n, dtype=bool)
        for t in range(50, n - 1):
            # Iceberg absorption near resistance / 24h VWAP
            if macro_bear[t] and arr_5m_stoch_k[t] <= arr_5m_stoch_d[t]:
                for prev in [t-1, t-2]:
                    if abs_zscore[prev] >= abs_z and tc_ratios[prev] >= 1.3:
                        if highs[prev] >= vwaps_24h[prev] * band_dist:
                            if vwap_pos[prev] >= 0.50 and closes[t] < closes[prev] and closes[t] < opens[t]:
                                sig_ia[t] = True
                                break
        res = simulate_engine(sig_ia, leverage=5.0, risk_pct=0.03, atr_mult=1.3, tp1_r=1.8, tp2_r=3.2, be_r=0.85, cooldown_mins=60)
        print(f"IA_TBF | AbsZ={abs_z} BandDist={band_dist} -> Trades: {res['trades']} WR: {res['win_rate']}% PF: {res['profit_factor']} Net: ${res['net_pnl']} MaxDD: {res['max_drawdown']}%")

