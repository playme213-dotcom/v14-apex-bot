#!/usr/bin/env python3
import sys
import os
import time
import json
import numpy as np
import pandas as pd

def calculate_supertrend(df_htf, period=10, multiplier=3.0):
    hl2 = (df_htf['high'] + df_htf['low']) / 2.0
    tr1 = df_htf['high'] - df_htf['low']
    tr2 = (df_htf['high'] - df_htf['close'].shift(1)).abs()
    tr3 = (df_htf['low'] - df_htf['close'].shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.rolling(period).mean()

    basic_upper = hl2 + (multiplier * atr)
    basic_lower = hl2 - (multiplier * atr)
    
    n = len(df_htf)
    upper_band = np.zeros(n)
    lower_band = np.zeros(n)
    direction = np.zeros(n)
    
    closes = df_htf['close'].values
    b_up = basic_upper.values
    b_low = basic_lower.values
    
    for i in range(1, n):
        if b_up[i] < upper_band[i-1] or closes[i-1] > upper_band[i-1]:
            upper_band[i] = b_up[i]
        else:
            upper_band[i] = upper_band[i-1]
            
        if b_low[i] > lower_band[i-1] or closes[i-1] < lower_band[i-1]:
            lower_band[i] = b_low[i]
        else:
            lower_band[i] = lower_band[i-1]
            
        if closes[i] > upper_band[i-1]:
            direction[i] = 1
        elif closes[i] < lower_band[i-1]:
            direction[i] = -1
        else:
            direction[i] = direction[i-1] if i > 0 else 1
            
    df_htf['supertrend_dir'] = direction
    return df_htf

def calculate_psar(df_htf, af_start=0.02, af_step=0.02, af_max=0.2):
    n = len(df_htf)
    highs = df_htf['high'].values
    lows = df_htf['low'].values
    closes = df_htf['close'].values
    
    psar = np.zeros(n)
    psar_dir = np.zeros(n)
    af = af_start
    ep = 0.0
    
    if n < 2:
        df_htf['psar'] = closes
        df_htf['psar_dir'] = 1
        return df_htf
        
    bull = closes[1] > closes[0]
    psar[0] = lows[0] if bull else highs[0]
    psar_dir[0] = 1 if bull else -1
    ep = highs[0] if bull else lows[0]
    
    for i in range(1, n):
        prior_sar = psar[i-1]
        prior_dir = psar_dir[i-1]
        
        if prior_dir == 1:
            new_sar = prior_sar + af * (ep - prior_sar)
            new_sar = min(new_sar, lows[i-1], lows[i-2] if i > 1 else lows[i-1])
            if lows[i] < new_sar:
                psar_dir[i] = -1
                psar[i] = ep
                af = af_start
                ep = lows[i]
            else:
                psar_dir[i] = 1
                psar[i] = new_sar
                if highs[i] > ep:
                    ep = highs[i]
                    af = min(af + af_step, af_max)
        else:
            new_sar = prior_sar + af * (ep - prior_sar)
            new_sar = max(new_sar, highs[i-1], highs[i-2] if i > 1 else highs[i-1])
            if highs[i] > new_sar:
                psar_dir[i] = 1
                psar[i] = ep
                af = af_start
                ep = highs[i]
            else:
                psar_dir[i] = -1
                psar[i] = new_sar
                if lows[i] < ep:
                    ep = lows[i]
                    af = min(af + af_step, af_max)
                    
    df_htf['psar'] = psar
    df_htf['psar_dir'] = psar_dir
    return df_htf

def calculate_adx(df_htf, period=14):
    tr1 = df_htf['high'] - df_htf['low']
    tr2 = (df_htf['high'] - df_htf['close'].shift(1)).abs()
    tr3 = (df_htf['low'] - df_htf['close'].shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.rolling(period).mean()
    
    up_move = df_htf['high'] - df_htf['high'].shift(1)
    down_move = df_htf['low'].shift(1) - df_htf['low']
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    
    plus_di = 100 * (pd.Series(plus_dm, index=df_htf.index).rolling(period).mean() / (atr + 1e-9))
    minus_di = 100 * (pd.Series(minus_dm, index=df_htf.index).rolling(period).mean() / (atr + 1e-9))
    dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9))
    adx = dx.rolling(period).mean()
    
    df_htf['plus_di'] = plus_di
    df_htf['minus_di'] = minus_di
    df_htf['adx'] = adx
    return df_htf

def simulate_strategy_vectorized(signals, opens, highs, lows, closes, datetimes, leverage=2.0, fee_pct=0.0006, sl_pct=0.02, tp_pct=0.04, cooldown_bars=15):
    """
    signals: numpy array with values 1 (Long), -1 (Short), 0 (Neutral)
    Backtest simulating 1m candle by candle.
    Fee: 0.06% per trade (0.12% roundtrip taker fee)
    """
    n = len(closes)
    starting_balance = 10000.0
    equity = starting_balance
    peak_equity = starting_balance
    max_dd = 0.0
    
    trades = []
    pos_dir = 0
    entry_price = 0.0
    entry_idx = 0
    last_exit_idx = -999999
    
    for i in range(1, n):
        sig = signals[i-1] # previous bar closed signal
        c_open = opens[i]
        c_high = highs[i]
        c_low = lows[i]
        c_close = closes[i]
        
        # 1. Position management
        if pos_dir != 0:
            exit_trade = False
            exit_price = c_close
            exit_reason = ""
            
            if pos_dir == 1:
                # Check SL
                sl_level = entry_price * (1.0 - sl_pct)
                tp_level = entry_price * (1.0 + tp_pct)
                if c_low <= sl_level:
                    exit_trade = True
                    exit_price = min(c_open, sl_level)
                    exit_reason = "STOP_LOSS"
                elif c_high >= tp_level:
                    exit_trade = True
                    exit_price = max(c_open, tp_level)
                    exit_reason = "TAKE_PROFIT"
                elif sig == -1:
                    exit_trade = True
                    exit_price = c_open
                    exit_reason = "REVERSAL_SIGNAL"
                elif (i - entry_idx) >= 1440: # Max 24h hold
                    exit_trade = True
                    exit_price = c_close
                    exit_reason = "TIME_EXPIRY"
            else: # pos_dir == -1
                sl_level = entry_price * (1.0 + sl_pct)
                tp_level = entry_price * (1.0 - tp_pct)
                if c_high >= sl_level:
                    exit_trade = True
                    exit_price = max(c_open, sl_level)
                    exit_reason = "STOP_LOSS"
                elif c_low <= tp_level:
                    exit_trade = True
                    exit_price = min(c_open, tp_level)
                    exit_reason = "TAKE_PROFIT"
                elif sig == 1:
                    exit_trade = True
                    exit_price = c_open
                    exit_reason = "REVERSAL_SIGNAL"
                elif (i - entry_idx) >= 1440:
                    exit_trade = True
                    exit_price = c_close
                    exit_reason = "TIME_EXPIRY"
                    
            if exit_trade:
                if pos_dir == 1:
                    raw_ret = (exit_price - entry_price) / entry_price
                else:
                    raw_ret = (entry_price - exit_price) / entry_price
                
                # Sizing: 25% of current equity per position, with leverage
                pos_equity_fraction = 0.30
                net_ret = raw_ret * leverage - (2.0 * fee_pct * leverage)
                trade_pnl = (equity * pos_equity_fraction) * net_ret
                equity += trade_pnl
                
                trades.append({
                    "trade_id": len(trades) + 1,
                    "entry_time": str(datetimes[entry_idx]),
                    "exit_time": str(datetimes[i]),
                    "direction": "LONG" if pos_dir == 1 else "SHORT",
                    "entry_price": round(float(entry_price), 4),
                    "exit_price": round(float(exit_price), 4),
                    "pnl_usd": round(float(trade_pnl), 2),
                    "pnl_pct": round(float(net_ret * 100), 2),
                    "exit_reason": exit_reason,
                    "equity_after": round(float(equity), 2),
                    "hold_bars": int(i - entry_idx)
                })
                
                pos_dir = 0
                last_exit_idx = i
                if equity > peak_equity:
                    peak_equity = equity
                dd = (equity - peak_equity) / peak_equity * 100.0
                if dd < max_dd:
                    max_dd = dd
                    
        # 2. Check entry
        if pos_dir == 0 and sig != 0 and (i - last_exit_idx) >= cooldown_bars and equity > 500:
            pos_dir = sig
            entry_price = c_open
            entry_idx = i
            
    # Compute performance metrics
    n_trades = len(trades)
    if n_trades > 0:
        pnls = [t['pnl_usd'] for t in trades]
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p <= 0]
        win_rate = (len(wins) / n_trades) * 100.0
        tot_win = sum(wins)
        tot_loss = abs(sum(losses))
        profit_factor = (tot_win / tot_loss) if tot_loss > 0 else 999.0
        net_pnl = equity - starting_balance
        return_pct = (net_pnl / starting_balance) * 100.0
    else:
        win_rate = 0.0
        profit_factor = 0.0
        net_pnl = 0.0
        return_pct = 0.0
        
    return {
        "trades_count": n_trades,
        "win_rate": round(win_rate, 2),
        "profit_factor": round(profit_factor, 3),
        "net_pnl": round(net_pnl, 2),
        "return_pct": round(return_pct, 2),
        "max_dd": round(max_dd, 2),
        "final_equity": round(equity, 2),
        "trade_journal": trades
    }

def main():
    t0 = time.time()
    csv_path = "/home/local-ai/Desktop/vultr/testresult/SOL_USDT_1m_1year.csv"
    print(f"Loading {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])
    n = len(df)
    print(f"Loaded {n} 1m rows in {time.time() - t0:.2f}s")
    
    # Precompute timeframes
    df['dt_15m'] = df['datetime'].dt.floor('15min')
    df['dt_1h'] = df['datetime'].dt.floor('1h')
    
    # 1. 15m Resampling
    df_15m = df.groupby('dt_15m').agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'
    }).dropna()
    
    # 2. 1H Resampling
    df_1h = df.groupby('dt_1h').agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'
    }).dropna()
    
    print("Computing indicators on 15m and 1h...")
    # EMA Cross: 12/26 and 9/21
    df_15m['ema9'] = df_15m['close'].ewm(span=9, adjust=False).mean()
    df_15m['ema21'] = df_15m['close'].ewm(span=21, adjust=False).mean()
    df_15m['ema50'] = df_15m['close'].ewm(span=50, adjust=False).mean()
    df_15m['ema200'] = df_15m['close'].ewm(span=200, adjust=False).mean()
    
    # MACD / PPO on 15m
    ema12 = df_15m['close'].ewm(span=12, adjust=False).mean()
    ema26 = df_15m['close'].ewm(span=26, adjust=False).mean()
    df_15m['macd_line'] = ema12 - ema26
    df_15m['macd_signal'] = df_15m['macd_line'].ewm(span=9, adjust=False).mean()
    df_15m['macd_hist'] = df_15m['macd_line'] - df_15m['macd_signal']
    
    # PPO
    df_15m['ppo_line'] = 100.0 * (ema12 - ema26) / (ema26 + 1e-9)
    df_15m['ppo_signal'] = df_15m['ppo_line'].ewm(span=9, adjust=False).mean()
    df_15m['ppo_hist'] = df_15m['ppo_line'] - df_15m['ppo_signal']
    
    # SuperTrend on 15m
    df_15m = calculate_supertrend(df_15m, period=10, multiplier=3.0)
    
    # Parabolic SAR on 15m
    df_15m = calculate_psar(df_15m, af_start=0.02, af_step=0.02, af_max=0.2)
    
    # ADX on 15m
    df_15m = calculate_adx(df_15m, period=14)
    
    # 1H HTF Trend Filter (EMA 50 / 200)
    df_1h['ema50'] = df_1h['close'].ewm(span=50, adjust=False).mean()
    df_1h['ema200'] = df_1h['close'].ewm(span=200, adjust=False).mean()
    df_1h['h1_bull'] = df_1h['close'] > df_1h['ema50']
    df_1h['h1_bear'] = df_1h['close'] < df_1h['ema50']
    
    # Shift indicators by 1 to prevent lookahead bias
    df_15m_shifted = df_15m[['ema9', 'ema21', 'ema50', 'ema200', 'macd_line', 'macd_signal', 'macd_hist', 
                             'ppo_line', 'ppo_signal', 'ppo_hist', 'supertrend_dir', 'psar_dir', 'adx', 'plus_di', 'minus_di']].shift(1)
    df_1h_shifted = df_1h[['h1_bull', 'h1_bear']].shift(1)
    
    # Merge onto 1m dataframe
    print("Merging HTF indicators onto 1m bars...")
    df = df.merge(df_15m_shifted.add_prefix('m15_'), left_on='dt_15m', right_index=True, how='left')
    df = df.merge(df_1h_shifted.add_prefix('h1_'), left_on='dt_1h', right_index=True, how='left')
    
    # Fill NAs
    df = df.ffill().fillna(0)
    
    opens = df['open'].values
    highs = df['high'].values
    lows = df['low'].values
    closes = df['close'].values
    datetimes = df['datetime'].values
    
    # Strategies definitions
    strategies = {}
    
    # 1. EMA Cross (EMA 9 / 21 with 1H Trend Filter)
    ema9 = df['m15_ema9'].values
    ema21 = df['m15_ema21'].values
    h1_bull = df['h1_h1_bull'].values
    h1_bear = df['h1_h1_bear'].values
    
    sig_ema = np.zeros(n, dtype=int)
    sig_ema[(ema9 > ema21) & (h1_bull == 1)] = 1
    sig_ema[(ema9 < ema21) & (h1_bear == 1)] = -1
    strategies['EMA_Cross_9_21_HTF'] = sig_ema
    
    # 2. MACD Histogram Reversal / Cross
    macd_hist = df['m15_macd_hist'].values
    macd_line = df['m15_macd_line'].values
    macd_sig = df['m15_macd_signal'].values
    sig_macd = np.zeros(n, dtype=int)
    sig_macd[(macd_line > macd_sig) & (macd_hist > 0) & (h1_bull == 1)] = 1
    sig_macd[(macd_line < macd_sig) & (macd_hist < 0) & (h1_bear == 1)] = -1
    strategies['MACD_Momentum_HTF'] = sig_macd
    
    # 3. PPO Cross
    ppo_hist = df['m15_ppo_hist'].values
    ppo_line = df['m15_ppo_line'].values
    ppo_sig = df['m15_ppo_signal'].values
    sig_ppo = np.zeros(n, dtype=int)
    sig_ppo[(ppo_line > ppo_sig) & (ppo_hist > 0) & (h1_bull == 1)] = 1
    sig_ppo[(ppo_line < ppo_sig) & (ppo_hist < 0) & (h1_bear == 1)] = -1
    strategies['PPO_Percentage_Oscillator_HTF'] = sig_ppo
    
    # 4. SuperTrend (10, 3.0) + ADX Confirmation
    st_dir = df['m15_supertrend_dir'].values
    adx = df['m15_adx'].values
    sig_st = np.zeros(n, dtype=int)
    sig_st[(st_dir == 1) & (adx > 25) & (h1_bull == 1)] = 1
    sig_st[(st_dir == -1) & (adx > 25) & (h1_bear == 1)] = -1
    strategies['SuperTrend_ADX_HTF'] = sig_st
    
    # 5. Parabolic SAR
    psar_dir = df['m15_psar_dir'].values
    sig_psar = np.zeros(n, dtype=int)
    sig_psar[(psar_dir == 1) & (adx > 20) & (h1_bull == 1)] = 1
    sig_psar[(psar_dir == -1) & (adx > 20) & (h1_bear == 1)] = -1
    strategies['Parabolic_SAR_ADX_HTF'] = sig_psar
    
    # 6. Pure ADX / DMI Breakout (+DI / -DI Cross with ADX > 25)
    plus_di = df['m15_plus_di'].values
    minus_di = df['m15_minus_di'].values
    sig_adx = np.zeros(n, dtype=int)
    sig_adx[(plus_di > minus_di) & (adx > 25) & (h1_bull == 1)] = 1
    sig_adx[(minus_di > plus_di) & (adx > 25) & (h1_bear == 1)] = -1
    strategies['ADX_DMI_Breakout_HTF'] = sig_adx
    
    # 7. Grand Multi-Trend Ensemble (EMA + SuperTrend + PPO + ADX)
    sig_ensemble = np.zeros(n, dtype=int)
    long_ensemble = (ema9 > ema21) & (st_dir == 1) & (ppo_hist > 0) & (adx > 20) & (h1_bull == 1)
    short_ensemble = (ema9 < ema21) & (st_dir == -1) & (ppo_hist < 0) & (adx > 20) & (h1_bear == 1)
    sig_ensemble[long_ensemble] = 1
    sig_ensemble[short_ensemble] = -1
    strategies['Trend_Multi_Confluence_Ensemble'] = sig_ensemble
    
    print("\nRunning backtests across all Trend & Momentum strategies...")
    results = {}
    out_dir = "/home/local-ai/Desktop/vultr/testresult"
    os.makedirs(out_dir, exist_ok=True)
    
    summary_table = []
    
    for name, sig_arr in strategies.items():
        print(f"Simulating {name}...")
        res = simulate_strategy_vectorized(
            sig_arr, opens, highs, lows, closes, datetimes,
            leverage=2.5, fee_pct=0.0006, sl_pct=0.018, tp_pct=0.045, cooldown_bars=30
        )
        journal = res.pop("trade_journal")
        results[name] = {
            "metrics": res,
            "trade_count": len(journal),
            "trade_journal_sample": journal[-50:] if len(journal) > 50 else journal
        }
        summary_table.append({
            "Strategy": name,
            "Trades": res["trades_count"],
            "Win Rate (%)": res["win_rate"],
            "Profit Factor": res["profit_factor"],
            "Net PnL ($)": res["net_pnl"],
            "Return (%)": res["return_pct"],
            "Max DD (%)": res["max_dd"]
        })
        print(f"-> Trades: {res['trades_count']} | WR: {res['win_rate']}% | PF: {res['profit_factor']} | Net PnL: ${res['net_pnl']} | Max DD: {res['max_dd']}%")

    # Save full JSON to destination
    output_json = os.path.join(out_dir, "SWARM_TREND_RESULTS.json")
    with open(output_json, "w") as f:
        json.dump(results, f, indent=2)
    print(f"\n[DONE] Saved full results to {output_json}")
    
    # Save CSV summary
    df_summary = pd.DataFrame(summary_table)
    summary_csv = os.path.join(out_dir, "SWARM_TREND_SUMMARY.csv")
    df_summary.to_csv(summary_csv, index=False)
    print(f"[DONE] Saved summary to {summary_csv}")
    print("\nSummary Table:")
    print(df_summary.to_string(index=False))

if __name__ == '__main__':
    main()
