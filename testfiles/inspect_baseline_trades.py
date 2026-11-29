import bisect
import pandas as pd
import numpy as np
import run_sprint22_trade_imbalance as s

df_15m = s.df_15m_all
df_15m['vol_ma20'] = df_15m['volume'].rolling(20).mean()
df_15m['vol_ratio'] = df_15m['volume'] / (df_15m['vol_ma20'] + 1e-9)
df_15m['trades_q20_24h'] = df_15m['trades_count'].rolling(96).quantile(0.20)
df_15m['trades_q30_24h'] = df_15m['trades_count'].rolling(96).quantile(0.30)
df_15m['trades_q50_24h'] = df_15m['trades_count'].rolling(96).quantile(0.50)
df_15m['trades_ma20'] = df_15m['trades_count'].rolling(20).mean()
df_15m['trades_ratio'] = df_15m['trades_count'] / (df_15m['trades_ma20'] + 1e-9)
df_15m['trades_q20_global'] = df_15m['trades_count'].quantile(0.20)

m15_d = df_15m.to_dict('index')

# Run baseline logic and capture the 15m stats for each entered trade
cooldown = 90
last_exit_idx = -999999
position = None
n = s.n
trades_info = []

for t in range(15000, n):
    cur_o, cur_h, cur_l, cur_c, cur_v = s.opens[t], s.highs[t], s.lows[t], s.closes[t], s.volumes[t]

    if position is not None:
        mins_in = t - position['entry_bar']
        if not position['be_active'] and cur_l <= position['entry'] - 1.0 * position['sl_dist']:
            position['be_active'] = True
            position['sl'] = position['entry'] - 0.05 * position['sl_dist']
        if cur_h >= position['sl']:
            last_exit_idx = t
            position = None
            continue
        elif not position['tp1_hit'] and cur_l <= position['tp1']:
            position['tp1_hit'] = True
            position['be_active'] = True
            position['sl'] = position['entry'] - 0.05 * position['sl_dist']
        elif position['tp1_hit'] and cur_l <= position['tp2']:
            last_exit_idx = t
            position = None
            continue
        elif mins_in >= 180:
            last_exit_idx = t
            position = None
            continue

    if position is None:
        if t - last_exit_idx < cooldown: continue
        if not s.htf_pass[t]: continue
        lookback_high = s.rolling_high_60[t]
        if np.isnan(lookback_high) or cur_h < lookback_high * 0.992: continue
        if cur_c > s.rolling_24h_vwap_arr[t] * 1.001: continue
        pct_b = s.bb_pct_b_arr[t]
        if pct_b < 0.40 or pct_b > 0.95: continue
        if s.cmf_15m_arr[t] > 0.05: continue
        if not s.stoch_bear_cross_arr[t]: continue
        if not s.dual_vw_macd_arr[t]: continue
        v_rat = s.vol_ratios[t]
        if np.isnan(v_rat) or v_rat < 1.5: continue
        if not s.obv_below_ema_arr[t]: continue

        candle_range = cur_h - cur_l
        if candle_range <= 0.05: continue
        body = abs(cur_c - cur_o)
        upper_wick = cur_h - max(cur_o, cur_c)
        is_rejection = (upper_wick >= body * 1.2) and (cur_c < cur_o)
        is_bear_engulf = (cur_c < cur_o) and (body / candle_range > 0.65) and (cur_c < s.closes[t-1])

        if is_rejection or is_bear_engulf:
            atr_val = s.atr_1h_arr[t]
            sl_price = round(lookback_high + 0.25 * atr_val, 2)
            sl_dist = sl_price - cur_c
            if sl_dist < 0.20 or sl_dist > 2.00: continue

            # Get 15m candle properties
            cur_15m = pd.Timestamp(s.dt_15m_arr[t], tz='UTC')
            idx_15m = bisect.bisect_left(s.m15_keys, cur_15m) - 1
            b_15m = m15_d[s.m15_keys[idx_15m]]

            trades_info.append({
                'bar': t,
                'datetime': str(s.df['datetime'].iloc[t]),
                '15m_vol': b_15m['volume'],
                '15m_vol_ratio': b_15m['vol_ratio'],
                '15m_trades': b_15m['trades_count'],
                '15m_trades_ratio': b_15m['trades_ratio'],
                'trades_q20_24h': b_15m['trades_q20_24h'],
                'trades_q50_24h': b_15m['trades_q50_24h'],
                'trades_q20_global': b_15m['trades_q20_global'],
                'is_q20_24h': b_15m['trades_count'] <= b_15m['trades_q20_24h'],
                'is_q50_24h': b_15m['trades_count'] <= b_15m['trades_q50_24h'],
                'is_trades_ratio_le_1': b_15m['trades_ratio'] <= 1.0,
                'is_trades_ratio_le_08': b_15m['trades_ratio'] <= 0.8,
                'is_vol_ratio_ge_15': b_15m['vol_ratio'] >= 1.5,
                'is_vol_ratio_ge_12': b_15m['vol_ratio'] >= 1.2
            })

            position = {
                'entry_bar': t, 'entry': cur_c, 'sl': sl_price, 'sl_dist': sl_dist,
                'tp1': round(cur_c - 2.0 * sl_dist, 2), 'tp2': round(cur_c - 3.5 * sl_dist, 2),
                'tp1_hit': False, 'be_active': False
            }

res_df = pd.DataFrame(trades_info)
print(f"Total Baseline trades: {len(res_df)}")
print(res_df[['datetime', '15m_vol_ratio', '15m_trades', '15m_trades_ratio', 'is_q20_24h', 'is_q50_24h', 'is_trades_ratio_le_1', 'is_vol_ratio_ge_15']])
print("\nCounts:")
print("is_q20_24h:", res_df['is_q20_24h'].sum())
print("is_q50_24h:", res_df['is_q50_24h'].sum())
print("is_trades_ratio_le_1:", res_df['is_trades_ratio_le_1'].sum())
print("is_trades_ratio_le_08:", res_df['is_trades_ratio_le_08'].sum())
print("is_vol_ratio_ge_15:", res_df['is_vol_ratio_ge_15'].sum())
print("is_vol_ratio_ge_12:", res_df['is_vol_ratio_ge_12'].sum())
print("Hole Q20 (Trades <= Q20 & Vol >= 1.5x):", (res_df['is_q20_24h'] & res_df['is_vol_ratio_ge_15']).sum())
print("Hole Q50 (Trades <= Q50 & Vol >= 1.2x):", (res_df['is_q50_24h'] & res_df['is_vol_ratio_ge_12']).sum())
print("Trade Starvation (Trades Ratio <= 1.0 & Vol Ratio >= 1.2x):", (res_df['is_trades_ratio_le_1'] & res_df['is_vol_ratio_ge_12']).sum())
print("Trade Starvation (Trades Ratio <= 0.8 & Vol Ratio >= 1.2x):", (res_df['is_trades_ratio_le_08'] & res_df['is_vol_ratio_ge_12']).sum())
