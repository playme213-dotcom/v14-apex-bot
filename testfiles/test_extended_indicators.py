import pandas as pd
import numpy as np
import bisect

# Load base 1m data
csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
df = pd.read_csv(csv_path)
df['datetime'] = pd.to_datetime(df['datetime'])

df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_15m'] = df['datetime'].dt.floor('15min')
df['dt_5m'] = df['datetime'].dt.floor('5min')

# HTFs
df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
df_1d_all['ema50'] = df_1d_all['close'].ewm(span=50, adjust=False).mean()
df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)

df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)

df_1h_all = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1h_all['ema20'] = df_1h_all['close'].ewm(span=20, adjust=False).mean()
df_1h_all['ema50'] = df_1h_all['close'].ewm(span=50, adjust=False).mean()
df_1h_all['atr'] = (df_1h_all['high'] - df_1h_all['low']).rolling(14).mean()
delta = df_1h_all['close'].diff()
gain = (delta.where(delta > 0, 0)).rolling(14).mean()
loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
rs = gain / (loss + 1e-9)
df_1h_all['rsi'] = 100 - (100 / (1 + rs))

tr1 = df_1h_all['high'] - df_1h_all['low']
tr2 = (df_1h_all['high'] - df_1h_all['close'].shift(1)).abs()
tr3 = (df_1h_all['low'] - df_1h_all['close'].shift(1)).abs()
tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
atr14 = tr.rolling(14).mean()
up_move = df_1h_all['high'] - df_1h_all['high'].shift(1)
down_move = df_1h_all['low'].shift(1) - df_1h_all['low']
plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
plus_di = 100 * (pd.Series(plus_dm, index=df_1h_all.index).rolling(14).mean() / atr14)
minus_di = 100 * (pd.Series(minus_dm, index=df_1h_all.index).rolling(14).mean() / atr14)
dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9))
df_1h_all['adx'] = dx.rolling(14).mean()

# 15m Bollinger Bands
df_15m_all = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_15m_all['bb_mid'] = df_15m_all['close'].rolling(20).mean()
df_15m_all['bb_std'] = df_15m_all['close'].rolling(20).std()
df_15m_all['bb_up'] = df_15m_all['bb_mid'] + 2.0 * df_15m_all['bb_std']
df_15m_all['bb_low'] = df_15m_all['bb_mid'] - 2.0 * df_15m_all['bb_std']

# 5m Stochastic & MACD
df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
l14 = df_5m_all['low'].rolling(14).min()
h14 = df_5m_all['high'].rolling(14).max()
df_5m_all['stoch_k'] = 100 * (df_5m_all['close'] - l14) / (h14 - l14 + 1e-9)
df_5m_all['stoch_d'] = df_5m_all['stoch_k'].rolling(3).mean()

ema12 = df_5m_all['close'].ewm(span=12, adjust=False).mean()
ema26 = df_5m_all['close'].ewm(span=26, adjust=False).mean()
macd = ema12 - ema26
sig = macd.ewm(span=9, adjust=False).mean()
df_5m_all['macd_hist'] = macd - sig

# 1m Session VWAP (cumulative intraday)
typical_price = (df['high'] + df['low'] + df['close']) / 3.0
df['tp_vol'] = typical_price * df['volume']
df['cum_tp_vol'] = df.groupby('dt_1d')['tp_vol'].cumsum()
df['cum_vol'] = df.groupby('dt_1d')['volume'].cumsum()
df['vwap'] = df['cum_tp_vol'] / (df['cum_vol'] + 1e-9)

df['vol_ma20'] = df['volume'].rolling(20).mean()

d1_dict = df_1d_all.to_dict('index')
h4_dict = df_4h_all.to_dict('index')
h1_dict = df_1h_all.to_dict('index')
m15_dict = df_15m_all.to_dict('index')
m5_dict = df_5m_all.to_dict('index')

d1_keys = sorted(list(d1_dict.keys()))
h4_keys = sorted(list(h4_dict.keys()))
h1_keys = sorted(list(h1_dict.keys()))
m15_keys = sorted(list(m15_dict.keys()))
m5_keys = sorted(list(m5_dict.keys()))

dt_1d_arr = df['dt_1d'].values
dt_4h_arr = df['dt_4h'].values
dt_1h_arr = df['dt_1h'].values
dt_15m_arr = df['dt_15m'].values
dt_5m_arr = df['dt_5m'].values

highs = df['high'].values
lows = df['low'].values
opens = df['open'].values
closes = df['close'].values
volumes = df['volume'].values
vol_mas = df['vol_ma20'].values
vwaps = df['vwap'].values
datetimes = df['datetime'].values
n = len(df)

def simulate_strategy(params):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_time = None

    lookback_bars = params.get('lookback_bars', 60)
    proximity_factor = params.get('proximity_factor', 0.992)
    h4_slope_threshold = params.get('h4_slope_threshold', -0.02)
    be_threshold_r = params.get('be_threshold_r', 1.0)
    tp1_r = params.get('tp1_r', 2.0)
    tp2_r = params.get('tp2_r', 3.5)
    trail_trigger_r = params.get('trail_trigger_r', 2.5)
    trail_lock_r = params.get('trail_lock_r', 1.0)
    max_duration_hours = params.get('max_duration_hours', 3.0)
    cooldown_mins = params.get('cooldown_mins', 90)
    risk_per_trade_pct = params.get('risk_per_trade_pct', 0.035)
    max_leverage = params.get('max_leverage', 3.0)

    # Expanded indicators
    use_vwap = params.get('use_vwap', False) # price <= VWAP
    use_15m_bb = params.get('use_15m_bb', False) # price was rejected near/above upper BB or close <= mid
    use_5m_stoch = params.get('use_5m_stoch', False) # Stoch K was overbought (>70 or >80)
    use_5m_macd = params.get('use_5m_macd', False) # MACD hist <= 0
    vol_ladder_atr = params.get('vol_ladder_atr', False) # dynamic ATR sizing

    for t in range(15000, n):
        cur_dt = datetimes[t]
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

        if position is not None:
            if not position['tp1_hit']:
                mins_in = (cur_dt - position['entry_dt']) / np.timedelta64(1, 'm')
                if mins_in >= max_duration_hours * 60:
                    exit_price = cur_c
                    pnl = (position['entry'] - exit_price) * position['curr_size']
                    position['pnl'] += pnl
                    position['exit_time'] = str(cur_dt)
                    position['exit_price'] = exit_price
                    position['reason'] = 'TIME_EXIT'
                    equity += position['pnl']
                    trades.append(position)
                    last_exit_time = cur_dt
                    position = None
                    continue

            if not position['be_active']:
                if cur_l <= position['entry'] - be_threshold_r * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry']

            if position['tp1_hit'] and not position['runner_trailed']:
                if cur_l <= position['entry'] - trail_trigger_r * position['sl_dist']:
                    position['runner_trailed'] = True
                    position['sl'] = position['entry'] - trail_lock_r * position['sl_dist']

            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['pnl'] += pnl
                position['exit_time'] = str(cur_dt)
                position['exit_price'] = exit_price
                position['reason'] = 'SL' if not position['be_active'] else ('TRAIL_PROFIT' if position['runner_trailed'] else 'BE_STOP')
                equity += position['pnl']
                trades.append(position)
                last_exit_time = cur_dt
                position = None
                continue

            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['init_size'] * 0.5
                pnl = (position['entry'] - position['tp1']) * close_size
                position['pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry']

            elif position['tp1_hit'] and cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                position['pnl'] += pnl
                position['exit_time'] = str(cur_dt)
                position['exit_price'] = position['tp2']
                position['reason'] = 'TP2_RUNNER'
                equity += position['pnl']
                trades.append(position)
                last_exit_time = cur_dt
                position = None
                continue

        if position is None:
            if last_exit_time is not None:
                if (cur_dt - last_exit_time) / np.timedelta64(1, 'm') < cooldown_mins:
                    continue

            cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
            idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
            if idx_1d < 0: continue
            b_1d = d1_dict[d1_keys[idx_1d]]
            if b_1d['close'] > b_1d['ema20'] or b_1d['ema20_slope'] > 0:
                continue

            cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
            idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
            if idx_4h < 0: continue
            b_4h = h4_dict[h4_keys[idx_4h]]
            if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > h4_slope_threshold:
                continue

            cur_1h_bucket = pd.Timestamp(dt_1h_arr[t], tz='UTC')
            idx_1h = bisect.bisect_left(h1_keys, cur_1h_bucket) - 1
            if idx_1h < 0: continue
            b_1h = h1_dict[h1_keys[idx_1h]]
            if b_1h['close'] > b_1h['ema20'] or b_1h['ema20'] > b_1h['ema50']:
                continue
            if np.isnan(b_1h['adx']) or b_1h['adx'] < 22:
                continue
            if not np.isnan(b_1h['rsi']) and b_1h['rsi'] < 36:
                continue

            # 15m Bollinger check
            if use_15m_bb:
                cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
                idx_15m = bisect.bisect_left(m15_keys, cur_15m_bucket) - 1
                if idx_15m >= 0:
                    b_15m = m15_dict[m15_keys[idx_15m]]
                    if not np.isnan(b_15m['bb_up']) and cur_c > b_15m['bb_up']:
                        continue

            # 5m Stoch / MACD check
            if use_5m_stoch or use_5m_macd:
                cur_5m_bucket = pd.Timestamp(dt_5m_arr[t], tz='UTC')
                idx_5m = bisect.bisect_left(m5_keys, cur_5m_bucket) - 1
                if idx_5m >= 0:
                    b_5m = m5_dict[m5_keys[idx_5m]]
                    if use_5m_stoch and not np.isnan(b_5m['stoch_k']) and b_5m['stoch_k'] > 85:
                        continue
                    if use_5m_macd and not np.isnan(b_5m['macd_hist']) and b_5m['macd_hist'] > 0.10:
                        continue

            # VWAP check
            if use_vwap:
                cur_vwap = vwaps[t]
                if not np.isnan(cur_vwap) and cur_c > cur_vwap * 1.0015:
                    continue

            lookback_high = np.max(highs[max(0, t-lookback_bars):t])
            atr_1h = b_1h['atr'] if not np.isnan(b_1h['atr']) else 0.50
            if cur_h < lookback_high * proximity_factor:
                continue

            vol_ma = vol_mas[t]
            if not np.isnan(vol_ma) and cur_v < 0.85 * vol_ma:
                continue

            candle_range = cur_h - cur_l
            if candle_range <= 0.05: continue
            body = abs(cur_c - cur_o)
            upper_wick = cur_h - max(cur_o, cur_c)

            is_rejection = (upper_wick >= body * 1.2) and (cur_c < cur_o)
            is_bear_engulf = (cur_c < cur_o) and (body / candle_range > 0.65) and (cur_c < closes[t-1])

            if is_rejection or is_bear_engulf:
                entry_price = cur_c
                sl_price = round(lookback_high + 0.25 * atr_1h, 2)
                sl_dist = sl_price - entry_price
                if sl_dist < 0.20 or sl_dist > 2.00:
                    continue

                actual_risk = risk_per_trade_pct
                if vol_ladder_atr:
                    # Scale down risk when ATR is high, scale up slightly when low volatility
                    if atr_1h > 1.2: actual_risk *= 0.8
                    elif atr_1h < 0.6: actual_risk *= 1.15

                risk_dollars = equity * actual_risk
                position_size = risk_dollars / sl_dist
                max_allowable = (equity * max_leverage) / entry_price
                if position_size > max_allowable:
                    position_size = max_allowable

                position = {
                    'entry_dt': cur_dt,
                    'entry': entry_price,
                    'sl': sl_price,
                    'sl_dist': sl_dist,
                    'tp1': round(entry_price - tp1_r * sl_dist, 2),
                    'tp2': round(entry_price - tp2_r * sl_dist, 2),
                    'init_size': position_size,
                    'curr_size': position_size,
                    'tp1_hit': False,
                    'be_active': False,
                    'runner_trailed': False,
                    'pnl': 0.0
                }

    res_df = pd.DataFrame(trades)
    if len(trades) == 0:
        return 0, 0, 0, 0, 0
    wins = res_df[res_df['pnl'] > 0]['pnl'].sum()
    losses = abs(res_df[res_df['pnl'] < 0]['pnl'].sum())
    pf = wins / losses if losses > 0 else 999.0
    net = res_df['pnl'].sum()
    wr = (len(res_df[res_df['pnl'] > 0]) / len(res_df)) * 100

    eq_curve = [starting_balance]
    for p in res_df['pnl']: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100

    return len(trades), wr, net, pf, dd

# Test baseline vs expanded combinations
print("Testing Baseline vs Expanded Indicators:")
b_tr, b_wr, b_net, b_pf, b_dd = simulate_strategy({})
print(f"Baseline: Trades={b_tr}, WR={b_wr:.1f}%, Net=+${b_net:,.2f}, PF={b_pf:.2f}, MaxDD={b_dd:.2f}%")

v_tr, v_wr, v_net, v_pf, v_dd = simulate_strategy({'use_vwap': True})
print(f"With VWAP: Trades={v_tr}, WR={v_wr:.1f}%, Net=+${v_net:,.2f}, PF={v_pf:.2f}, MaxDD={v_dd:.2f}%")

bb_tr, bb_wr, bb_net, bb_pf, bb_dd = simulate_strategy({'use_15m_bb': True})
print(f"With 15m BB: Trades={bb_tr}, WR={bb_wr:.1f}%, Net=+${bb_net:,.2f}, PF={bb_pf:.2f}, MaxDD={bb_dd:.2f}%")

st_tr, st_wr, st_net, st_pf, st_dd = simulate_strategy({'use_5m_stoch': True})
print(f"With 5m Stoch: Trades={st_tr}, WR={st_wr:.1f}%, Net=+${st_net:,.2f}, PF={st_pf:.2f}, MaxDD={st_dd:.2f}%")

mc_tr, mc_wr, mc_net, mc_pf, mc_dd = simulate_strategy({'use_5m_macd': True})
print(f"With 5m MACD: Trades={mc_tr}, WR={mc_wr:.1f}%, Net=+${mc_net:,.2f}, PF={mc_pf:.2f}, MaxDD={mc_dd:.2f}%")

at_tr, at_wr, at_net, at_pf, at_dd = simulate_strategy({'vol_ladder_atr': True})
print(f"With ATR Ladder: Trades={at_tr}, WR={at_wr:.1f}%, Net=+${at_net:,.2f}, PF={at_pf:.2f}, MaxDD={at_dd:.2f}%")

all_tr, all_wr, all_net, all_pf, all_dd = simulate_strategy({
    'use_vwap': True, 'use_15m_bb': True, 'use_5m_stoch': True, 'use_5m_macd': True, 'vol_ladder_atr': True
})
print(f"All Expanded: Trades={all_tr}, WR={all_wr:.1f}%, Net=+${all_net:,.2f}, PF={all_pf:.2f}, MaxDD={all_dd:.2f}%")
