import time
import numpy as np
import pandas as pd

# Let's import the data and arrays directly from optimize_microstructure
from optimize_microstructure import (
    n, timestamps_min, opens, highs, lows, closes, volumes,
    vol_ratios, vwap_pos, upper_wicks, rolling_high20, rolling_high30,
    arr_5m_stoch_k, arr_5m_stoch_d, bar_deltas, cvd_30, macro_bear,
    vwaps_24h, abs_zscore, tc_ratios, arr_1h_atr,
    simulate_engine
)

# 1. STRAT4_OBI_ROUND_REJECT (Step=1.0 & Step=2.5)
sig_obi_1 = np.zeros(n, dtype=bool)
sig_obi_25 = np.zeros(n, dtype=bool)
for t in range(50, n - 1):
    if macro_bear[t] and arr_5m_stoch_k[t] <= arr_5m_stoch_d[t]:
        r1 = round(highs[t])
        if highs[t] >= r1 and closes[t] < r1 and upper_wicks[t] >= 0.30:
            if vol_ratios[t] >= 1.2 and (quote_volumes[t]/(volumes[t]+1e-9)) >= r1 - 0.25:
                sig_obi_1[t] = True
        r25 = round(highs[t] / 2.5) * 2.5
        if highs[t] >= r25 and closes[t] < r25 and upper_wicks[t] >= 0.30:
            if vol_ratios[t] >= 1.2 and (quote_volumes[t]/(volumes[t]+1e-9)) >= r25 - 0.25:
                sig_obi_25[t] = True

# 2. STRAT4_CVD_DIV_EXHAUSTION (LB=30, DivR=0.7)
sig_cvd = np.zeros(n, dtype=bool)
for t in range(60, n - 1):
    if macro_bear[t] and arr_5m_stoch_k[t] <= arr_5m_stoch_d[t]:
        prev_h = np.max(highs[t-30:t-5])
        prev_cvd = np.max(cvd_30[t-30:t-5])
        if highs[t] > prev_h and cvd_30[t] < prev_cvd * 0.70:
            if closes[t] < opens[t] and upper_wicks[t] >= 0.20:
                sig_cvd[t] = True

# 3. STRAT4_ICEBERG_ABSORPTION (AbsZ=1.8, BandDist=0.995)
sig_ia = np.zeros(n, dtype=bool)
for t in range(50, n - 1):
    if macro_bear[t] and arr_5m_stoch_k[t] <= arr_5m_stoch_d[t]:
        for prev in [t-1, t-2]:
            if abs_zscore[prev] >= 1.8 and tc_ratios[prev] >= 1.3:
                if highs[prev] >= vwaps_24h[prev] * 0.995:
                    if vwap_pos[prev] >= 0.50 and closes[t] < closes[prev] and closes[t] < opens[t]:
                        sig_ia[t] = True
                        break

# 4. STRAT4_TAKER_CLIMAX_BBD (VR=1.8, CVD_Filter=True)
sig_tc = np.zeros(n, dtype=bool)
for t in range(50, n - 1):
    if macro_bear[t] and arr_5m_stoch_k[t] <= arr_5m_stoch_d[t]:
        for prev in [t-1, t-2]:
            if vol_ratios[prev] >= 1.8 and vwap_pos[prev] >= 0.55 and upper_wicks[prev] >= 0.25:
                if cvd_30[prev] < np.max(cvd_30[max(0, prev-20):prev]) * 0.8:
                    if lows[t] < lows[prev] and closes[t] < opens[t]:
                        sig_tc[t] = True
                        break

# Check signal correlations
signals_matrix = np.column_stack([sig_obi_1.astype(int), sig_obi_25.astype(int), sig_cvd.astype(int), sig_ia.astype(int), sig_tc.astype(int)])
df_corr = pd.DataFrame(signals_matrix, columns=['OBI_1.0', 'OBI_2.5', 'CVD_DIV', 'ICEBERG_ABS', 'TAKER_CLIMAX']).corr()
print("\n--- Strategy Signal Correlation Matrix ---")
print(df_corr.round(3))

# Confluence Union (Any strategy triggers entry)
sig_ensemble_union = sig_obi_1 | sig_cvd | sig_ia
print(f"\nTotal Ensemble Union Signals: {np.sum(sig_ensemble_union):,}")

# Confluence Vote (At least 2 strategies agree within 5 bars)
roll_vote = pd.DataFrame(signals_matrix[:, [0, 2, 3, 4]]).rolling(5, min_periods=1).max().sum(axis=1).values
sig_ensemble_vote = (roll_vote >= 2) & macro_bear
print(f"Total Ensemble Voting (>=2 Confluence) Signals: {np.sum(sig_ensemble_vote):,}")

# Backtest individual benchmarks
print("\n=== BENCHMARK AT 5.0x ISOLATED LEVERAGE ===")
res_obi1 = simulate_engine(sig_obi_1, leverage=5.0, risk_pct=0.03, atr_mult=1.1, tp1_r=2.0, tp2_r=3.2, be_r=0.85, cooldown_mins=60)
print(f"1. OBI_PNR (Step 1.0): Trades: {res_obi1['trades']} | WR: {res_obi1['win_rate']}% | PF: {res_obi1['profit_factor']} | Net PnL: ${res_obi1['net_pnl']} (+{res_obi1['return_pct']}%) | MaxDD: {res_obi1['max_drawdown']}%")

res_obi25 = simulate_engine(sig_obi_25, leverage=5.0, risk_pct=0.03, atr_mult=1.1, tp1_r=2.0, tp2_r=3.2, be_r=0.85, cooldown_mins=60)
print(f"2. OBI_PNR (Step 2.5): Trades: {res_obi25['trades']} | WR: {res_obi25['win_rate']}% | PF: {res_obi25['profit_factor']} | Net PnL: ${res_obi25['net_pnl']} (+{res_obi25['return_pct']}%) | MaxDD: {res_obi25['max_drawdown']}%")

res_cvd = simulate_engine(sig_cvd, leverage=5.0, risk_pct=0.03, atr_mult=1.2, tp1_r=1.6, tp2_r=3.2, be_r=0.85, cooldown_mins=60)
print(f"3. CVD_DIV (LB 30): Trades: {res_cvd['trades']} | WR: {res_cvd['win_rate']}% | PF: {res_cvd['profit_factor']} | Net PnL: ${res_cvd['net_pnl']} (+{res_cvd['return_pct']}%) | MaxDD: {res_cvd['max_drawdown']}%")

res_ia = simulate_engine(sig_ia, leverage=5.0, risk_pct=0.03, atr_mult=1.3, tp1_r=1.8, tp2_r=3.2, be_r=0.85, cooldown_mins=60)
print(f"4. ICEBERG_ABS (VWAP Upper): Trades: {res_ia['trades']} | WR: {res_ia['win_rate']}% | PF: {res_ia['profit_factor']} | Net PnL: ${res_ia['net_pnl']} (+{res_ia['return_pct']}%) | MaxDD: {res_ia['max_drawdown']}%")

res_tc = simulate_engine(sig_tc, leverage=5.0, risk_pct=0.03, atr_mult=1.3, tp1_r=1.8, tp2_r=3.2, be_r=0.85, cooldown_mins=60)
print(f"5. TAKER_CLIMAX_BBD: Trades: {res_tc['trades']} | WR: {res_tc['win_rate']}% | PF: {res_tc['profit_factor']} | Net PnL: ${res_tc['net_pnl']} (+{res_tc['return_pct']}%) | MaxDD: {res_tc['max_drawdown']}%")

res_vote = simulate_engine(sig_ensemble_vote, leverage=5.0, risk_pct=0.03, atr_mult=1.1, tp1_r=2.0, tp2_r=3.5, be_r=0.85, cooldown_mins=60)
print(f"6. MICROSTRUCTURE CONFLUENCE ENSEMBLE (>=2 Models Vote): Trades: {res_vote['trades']} | WR: {res_vote['win_rate']}% | PF: {res_vote['profit_factor']} | Net PnL: ${res_vote['net_pnl']} (+{res_vote['return_pct']}%) | MaxDD: {res_vote['max_drawdown']}%")

