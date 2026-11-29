import pandas as pd
import numpy as np

from rank_all_strategies_1year import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, eval_single_strat
)

# Candidate 1: Chaikin Money Flow (CMF) Deep Distribution (< -0.10)
cmf_deep = (df['pass_15m_cmf'].values) & (df['dt_15m'].map(df.groupby('dt_15m').first().index.to_series()).isna() == False)
# Let's inspect 15m CMF directly
df_15m_c = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
hl_diff = (df_15m_c['high'] - df_15m_c['low']) + 1e-9
mfv = ((df_15m_c['close'] - df_15m_c['low']) - (df_15m_c['high'] - df_15m_c['close'])) / hl_diff * df_15m_c['volume']
cmf_15m = mfv.rolling(20).sum() / (df_15m_c['volume'].rolling(20).sum() + 1e-9)
sig_cmf = df['dt_15m'].map((cmf_15m < -0.05).shift(1)).fillna(False).values

# Candidate 2: Volume Weighted EMA Breakdown (VWEMA 15m < EMA 15m)
# Candidate 3: Parabolic SAR Breakdown (15m)
# Candidate 4: Elder Ray Bear Power Spike
typical_15m = (df_15m_c['high'] + df_15m_c['low'] + df_15m_c['close']) / 3.0
ema13_15m = df_15m_c['close'].ewm(span=13, adjust=False).mean()
bear_power_15m = df_15m_c['low'] - ema13_15m
sig_elder = df['dt_15m'].map((bear_power_15m < bear_power_15m.shift(1)).shift(1)).fillna(False).values

# Candidate 5: Relative Volatility Index (RVI) Exhaustion
rvi_sig = (vol_ratios_1m > 1.8) & (closes < opens) & (closes < vwap_24h_arr * 0.998)

candidates = {
    'CMF Capital Outflow': {'weight': 20, 'tp1': 2.0, 'tp2': 3.5, 'be': 1.0, 'sig': sig_cmf},
    'Elder Ray Bear Thrust': {'weight': 20, 'tp1': 2.0, 'tp2': 3.5, 'be': 1.0, 'sig': sig_elder},
    'VWAP Discount Impulsive Flush': {'weight': 25, 'tp1': 2.2, 'tp2': 4.0, 'be': 1.2, 'sig': rvi_sig}
}

for name, cfg in candidates.items():
    res = eval_single_strat(name, cfg)
    print(f"[{res['name']:30}] Trades: {res['trades']:3} | WR: {res['win_rate']:5.2f}% | PnL: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | Max DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f}")
