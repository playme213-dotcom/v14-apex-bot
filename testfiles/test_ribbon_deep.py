import sys, os, time, json
import numpy as np, pandas as pd

CSV_PATH = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'
df = pd.read_csv(CSV_PATH)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_15m'] = df['datetime'].dt.floor('15min')

# HTF filters
df_1d = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_1d['ema20'] = df_1d['close'].ewm(span=20, adjust=False).mean()
df_1d['ema20_slope'] = df_1d['ema20'] - df_1d['ema20'].shift(1)
s_1d_bear = ((df_1d['close'] <= df_1d['ema20']) & (df_1d['ema20_slope'] <= 0)).shift(1).fillna(False)
df['pass_1d'] = df['dt_1d'].map(s_1d_bear).fillna(False).astype(bool)

df_4h = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_4h['ema20'] = df_4h['close'].ewm(span=20, adjust=False).mean()
df_4h['ema50'] = df_4h['close'].ewm(span=50, adjust=False).mean()
df_4h['ema20_slope'] = df_4h['ema20'] - df_4h['ema20'].shift(1)
s_4h_bear = ((df_4h['ema20'] <= df_4h['ema50']) & (df_4h['ema20_slope'] <= 0)).shift(1).fillna(False)
df['pass_4h'] = df['dt_4h'].map(s_4h_bear).fillna(False).astype(bool)

df_1h = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_1h['atr'] = (df_1h['high'] - df_1h['low']).rolling(14).mean()
atr_1h_s = df_1h['atr'].shift(1).fillna(0.50)
df['atr_1h'] = df['dt_1h'].map(atr_1h_s).fillna(0.50).astype(float)

# 15m Indicators
df_15m = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()

# GMMA Ribbon definition (ST: 3, 5, 8, 10, 12, 15; LT: 30, 35, 40, 45, 50, 60)
st_emas = [df_15m['close'].ewm(span=s, adjust=False).mean() for s in [3, 5, 8, 10, 12, 15]]
lt_emas = [df_15m['close'].ewm(span=s, adjust=False).mean() for s in [30, 35, 40, 45, 50, 60]]
st_max = pd.concat(st_emas, axis=1).max(axis=1)
st_min = pd.concat(st_emas, axis=1).min(axis=1)
lt_max = pd.concat(lt_emas, axis=1).max(axis=1)
lt_min = pd.concat(lt_emas, axis=1).min(axis=1)

# Classic 4-EMA ribbon (8, 13, 21, 55)
ema8 = df_15m['close'].ewm(span=8, adjust=False).mean()
ema13 = df_15m['close'].ewm(span=13, adjust=False).mean()
ema21 = df_15m['close'].ewm(span=21, adjust=False).mean()
ema55 = df_15m['close'].ewm(span=55, adjust=False).mean()

# Cross triggers on 15m:
# 1. GMMA cross: st_max < lt_min fresh cross
df_15m['gmma_cross'] = (st_max < lt_min) & (st_max.shift(1) >= lt_min.shift(1))
# 2. Classic 8/21 cross: ema8 < ema21 fresh cross
df_15m['cross_8_21'] = (ema8 < ema21) & (ema8.shift(1) >= ema21.shift(1))
# 3. Fast 5/13 cross: ema5 < ema13 fresh cross
ema5 = df_15m['close'].ewm(span=5, adjust=False).mean()
df_15m['cross_5_13'] = (ema5 < ema13) & (ema5.shift(1) >= ema13.shift(1))

# ADX on 15m
tr1_15 = df_15m['high'] - df_15m['low']
tr2_15 = (df_15m['high'] - df_15m['close'].shift(1)).abs()
tr3_15 = (df_15m['low'] - df_15m['close'].shift(1)).abs()
tr_15 = pd.concat([tr1_15, tr2_15, tr3_15], axis=1).max(axis=1)
atr_15 = tr_15.rolling(14).mean()
up_15 = df_15m['high'] - df_15m['high'].shift(1)
dn_15 = df_15m['low'].shift(1) - df_15m['low']
p_dm_15 = np.where((up_15 > dn_15) & (up_15 > 0), up_15, 0.0)
m_dm_15 = np.where((dn_15 > up_15) & (dn_15 > 0), dn_15, 0.0)
p_di_15 = 100 * (pd.Series(p_dm_15, index=df_15m.index).rolling(14).mean() / (atr_15 + 1e-9))
m_di_15 = 100 * (pd.Series(m_dm_15, index=df_15m.index).rolling(14).mean() / (atr_15 + 1e-9))
dx_15 = 100 * ((p_di_15 - m_di_15).abs() / (p_di_15 + m_di_15 + 1e-9))
df_15m['adx'] = dx_15.rolling(14).mean()
df_15m['adx_slope'] = df_15m['adx'] - df_15m['adx'].shift(1)
df_15m['p_di'] = p_di_15
df_15m['m_di'] = m_di_15

# Map to 1m
df['is_15m_start'] = df['datetime'].dt.minute % 15 == 0
df['gmma_cross'] = df['dt_15m'].map(df_15m['gmma_cross'].shift(1)).fillna(False).astype(bool)
df['cross_8_21'] = df['dt_15m'].map(df_15m['cross_8_21'].shift(1)).fillna(False).astype(bool)
df['cross_5_13'] = df['dt_15m'].map(df_15m['cross_5_13'].shift(1)).fillna(False).astype(bool)
df['adx'] = df['dt_15m'].map(df_15m['adx'].shift(1)).fillna(0.0).astype(float)
df['adx_slope'] = df['dt_15m'].map(df_15m['adx_slope'].shift(1)).fillna(0.0).astype(float)
df['p_di'] = df['dt_15m'].map(df_15m['p_di'].shift(1)).fillna(0.0).astype(float)
df['m_di'] = df['dt_15m'].map(df_15m['m_di'].shift(1)).fillna(0.0).astype(float)

opens = df['open'].values
highs = df['high'].values
lows = df['low'].values
closes = df['close'].values
atr_1h_arr = df['atr_1h'].values
n = len(df)

def run_backtest_sim(sig, leverage=5.0, fee_pct=0.0006, risk_pct=0.035, tp1_r=2.0, tp2_r=3.5, sl_atr_mult=1.5, max_hold=720, cooldown=45):
    equity = 10000.0
    peak_eq = 10000.0
    max_dd = 0.0
    trades = []
    pos = None
    last_exit = -9999
    
    for t in range(1440, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]
        
        if pos is not None:
            mins = t - pos['entry_bar']
            if not pos['be_active'] and cur_l <= pos['entry'] - pos['sl_dist']:
                pos['be_active'] = True
                pos['sl'] = pos['entry'] - 0.05 * pos['sl_dist']
                
            if cur_h >= pos['sl']:
                ex = max(cur_o, pos['sl'])
                gross = (pos['entry'] - ex) * pos['curr_size']
                net_pnl = gross - (ex * pos['curr_size'] * fee_pct)
                pos['pnl'] += net_pnl
                equity += net_pnl
                trades.append(pos)
                pos = None
                last_exit = t
                if equity > peak_eq: peak_eq = equity
                dd = (peak_eq - equity) / peak_eq * 100.0
                if dd > max_dd: max_dd = dd
                continue
                
            if not pos['tp1_hit'] and cur_l <= pos['tp1']:
                pos['tp1_hit'] = True
                ex = pos['tp1']
                part = pos['init_size'] * 0.50
                gross = (pos['entry'] - ex) * part
                net_pnl = gross - (ex * part * fee_pct)
                pos['pnl'] += net_pnl
                pos['curr_size'] -= part
                equity += net_pnl
                pos['sl'] = pos['entry'] - 0.05 * pos['sl_dist']
                pos['be_active'] = True
                if equity > peak_eq: peak_eq = equity
                dd = (peak_eq - equity) / peak_eq * 100.0
                if dd > max_dd: max_dd = dd
                
            if pos['curr_size'] > 0 and cur_l <= pos['tp2']:
                ex = pos['tp2']
                gross = (pos['entry'] - ex) * pos['curr_size']
                net_pnl = gross - (ex * pos['curr_size'] * fee_pct)
                pos['pnl'] += net_pnl
                equity += net_pnl
                trades.append(pos)
                pos = None
                last_exit = t
                if equity > peak_eq: peak_eq = equity
                dd = (peak_eq - equity) / peak_eq * 100.0
                if dd > max_dd: max_dd = dd
                continue
                
            if mins >= max_hold:
                ex = cur_c
                gross = (pos['entry'] - ex) * pos['curr_size']
                net_pnl = gross - (ex * pos['curr_size'] * fee_pct)
                pos['pnl'] += net_pnl
                equity += net_pnl
                trades.append(pos)
                pos = None
                last_exit = t
                if equity > peak_eq: peak_eq = equity
                dd = (peak_eq - equity) / peak_eq * 100.0
                if dd > max_dd: max_dd = dd
                continue
                
        if pos is None:
            if t - last_exit < cooldown: continue
            if not sig[t]: continue
            
            entry = cur_c
            sl = round(entry + sl_atr_mult * atr_1h_arr[t], 2)
            dist = sl - entry
            if dist <= 0.05: continue
            
            sz = min((equity * risk_pct / dist) * leverage, (equity * leverage) / entry)
            if sz <= 0: continue
            
            fee = entry * sz * fee_pct
            pos = {
                'entry_bar': t, 'entry': entry, 'sl': sl, 'sl_dist': dist,
                'tp1': round(entry - tp1_r * dist, 2), 'tp2': round(entry - tp2_r * dist, 2),
                'init_size': sz, 'curr_size': sz, 'be_active': False, 'tp1_hit': False,
                'pnl': -fee
            }
            
    tot = len(trades)
    wins = [tr for tr in trades if tr['pnl'] > 0]
    losses = [tr for tr in trades if tr['pnl'] <= 0]
    wr = len(wins)/tot*100.0 if tot>0 else 0
    gw = sum(tr['pnl'] for tr in wins) if wins else 0
    gl = abs(sum(tr['pnl'] for tr in losses)) if losses else 1e-9
    pf = gw/gl if gl>0 else 999.0
    return {
        'trades': tot, 'win_rate': round(wr, 2), 'pf': round(pf, 3),
        'net_pnl': round(equity - 10000.0, 2), 'return_pct': round((equity-10000.0)/100.0, 2),
        'max_dd': round(-max_dd, 2)
    }

# ADX thresholds: 20, 25
adx_exp_20 = (df['adx'] >= 20) & (df['adx_slope'] > 0) & (df['m_di'] > df['p_di'])
adx_exp_25 = (df['adx'] >= 25) & (df['adx_slope'] > 0) & (df['m_di'] > df['p_di'])

tests = [
    ("GMMA Cross + ADX>=20 Exp", df['gmma_cross'] & adx_exp_20 & df['is_15m_start']),
    ("GMMA Cross + ADX>=20 Exp + 4H Bear", df['gmma_cross'] & adx_exp_20 & df['pass_4h'] & df['is_15m_start']),
    ("GMMA Cross + ADX>=25 Exp + 4H Bear", df['gmma_cross'] & adx_exp_25 & df['pass_4h'] & df['is_15m_start']),
    ("EMA 8/21 Cross + ADX>=20 Exp", df['cross_8_21'] & adx_exp_20 & df['is_15m_start']),
    ("EMA 8/21 Cross + ADX>=20 Exp + 4H Bear", df['cross_8_21'] & adx_exp_20 & df['pass_4h'] & df['is_15m_start']),
    ("EMA 8/21 Cross + ADX>=25 Exp + 4H Bear", df['cross_8_21'] & adx_exp_25 & df['pass_4h'] & df['is_15m_start']),
    ("EMA 5/13 Cross + ADX>=20 Exp + 4H Bear", df['cross_5_13'] & adx_exp_20 & df['pass_4h'] & df['is_15m_start']),
]

for label, s in tests:
    res = run_backtest_sim(s.values)
    print(f"{label:45} | Trades: {res['trades']:3} | WR: {res['win_rate']:5.2f}% | PF: {res['pf']:.3f} | Ret: {res['return_pct']:+7.2f}% | DD: {res['max_dd']:6.2f}%")

