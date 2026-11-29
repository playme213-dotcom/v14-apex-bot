import pandas as pd
import numpy as np

# Let's inspect test candidates for Strategy 12
from rank_all_strategies_1year import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, eval_single_strat
)

# Candidate A: Stochastic RSI Oversold Reversal Breakdown (5m)
sig_stoch_break = df['pass_5m_stoch'].values & (closes < opens)

# Candidate B: Bollinger Band %b breakdown (< 0.20 on 15m)
sig_bb_break = (df['pass_15m_bb'].values) & (closes < opens) & (vol_ratios_1m > 1.4)

# Candidate C: Dual VWAP MACD Cross continuation (5m)
sig_vwmacd = df['pass_5m_macd'].values & (closes < opens)

# Candidate D: Chaikin Volatility Squeeze (15m)
# Let's test Candidate A, B, C
candidates = {
    'StochRSI Momentum Break': {'weight': 20, 'tp1': 1.8, 'tp2': 3.2, 'be': 1.0, 'sig': sig_stoch_break},
    'Bollinger Band Flush': {'weight': 20, 'tp1': 1.8, 'tp2': 3.2, 'be': 1.0, 'sig': sig_bb_break},
    'Dual VW-MACD Flush': {'weight': 20, 'tp1': 1.8, 'tp2': 3.2, 'be': 1.0, 'sig': sig_vwmacd}
}

for name, cfg in candidates.items():
    res = eval_single_strat(name, cfg)
    print(f"[{res['name']:25}] Trades: {res['trades']:3} | WR: {res['win_rate']:5.2f}% | PnL: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | Max DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f}")
