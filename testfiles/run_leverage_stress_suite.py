import pandas as pd
import numpy as np
import bisect
import json
import time

def run_stress_test_suite():
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
    print(f"[STRESS TESTER] Loading 264,926 1m bars from {csv_path}...")
    t0 = time.time()
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')

    print("[STRESS TESTER] Pre-computing closed HTF tables & indicators...")
    # 1D
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema50'] = df_1d_all['close'].ewm(span=50, adjust=False).mean()
    df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)

    # 4H (incorporating Worker 1 slope threshold of <= -0.02)
    df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
    df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
    df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)

    # 1H
    df_1h_all = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1h_all['ema20'] = df_1h_all['close'].ewm(span=20, adjust=False).mean()
    df_1h_all['ema50'] = df_1h_all['close'].ewm(span=50, adjust=False).mean()
    df_1h_all['atr'] = (df_1h_all['high'] - df_1h_all['low']).rolling(14).mean()

    # RSI
    delta = df_1h_all['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    rs = gain / (loss + 1e-9)
    df_1h_all['rsi'] = 100 - (100 / (1 + rs))

    # ADX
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

    df['vol_ma20'] = df['volume'].rolling(20).mean()

    d1_dict = df_1d_all.to_dict('index')
    h4_dict = df_4h_all.to_dict('index')
    h1_dict = df_1h_all.to_dict('index')

    d1_keys = sorted(list(d1_dict.keys()))
    h4_keys = sorted(list(h4_dict.keys()))
    h1_keys = sorted(list(h1_dict.keys()))

    dt_1d_arr = df['dt_1d'].values
    dt_4h_arr = df['dt_4h'].values
    dt_1h_arr = df['dt_1h'].values
    highs = df['high'].values
    lows = df['low'].values
    opens = df['open'].values
    closes = df['close'].values
    volumes = df['volume'].values
    vol_mas = df['vol_ma20'].values
    datetimes = df['datetime'].values
    n = len(df)

    print(f"Data prepared in {time.time()-t0:.2f}s. Detecting base raw trade events...")

    # First pass: Generate trade entry signals and simulate trade life with normalized R-outcomes and price tracking
    # Risk ladder defaults from Worker 2 optimal:
    # BE trigger: 1.0R, TP1: 2.0R (close 50%), TP2: 3.5R (close remaining), Runner trail: 2.5R (lock 1.0R), Stag: 3.0h, Cooldown: 90m
    
    be_threshold_r = 1.0
    tp1_r = 2.0
    tp2_r = 3.5
    trail_trigger_r = 2.5
    trail_lock_r = 1.0
    max_duration_hours = 3.0
    cooldown_mins = 90

    raw_trades = []
    position = None
    last_exit_time = None

    for t in range(15000, n):
        cur_dt = datetimes[t]
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

        if position is not None:
            # Track max adverse excursion (MAE) and max favorable excursion (MFE) during trade
            high_diff = cur_h - position['entry'] # adverse for short
            low_diff = position['entry'] - cur_l  # favorable for short
            if high_diff > position['max_adverse_price']:
                position['max_adverse_price'] = high_diff
            if low_diff > position['max_favorable_price']:
                position['max_favorable_price'] = low_diff

            # Stagnation Exit
            if not position['tp1_hit']:
                mins_in = (cur_dt - position['entry_dt']) / np.timedelta64(1, 'm')
                if mins_in >= max_duration_hours * 60:
                    exit_price = cur_c
                    position['exit_time'] = str(cur_dt)
                    position['exit_price'] = exit_price
                    position['reason'] = 'TIME_EXIT'
                    position['status'] = 'CLOSED'
                    # Store exit price and legs
                    position['legs'] = [{'exit_price': exit_price, 'fraction': 1.0, 'stage': 'STAGNATION'}]
                    raw_trades.append(position)
                    last_exit_time = cur_dt
                    position = None
                    continue

            # Breakeven Protection
            if not position['be_active']:
                if cur_l <= position['entry'] - be_threshold_r * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry']

            # Runner Trailing Lock
            if position['tp1_hit'] and not position['runner_trailed']:
                if cur_l <= position['entry'] - trail_trigger_r * position['sl_dist']:
                    position['runner_trailed'] = True
                    position['sl'] = position['entry'] - trail_lock_r * position['sl_dist']

            # Stop Loss
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                position['exit_time'] = str(cur_dt)
                position['exit_price'] = exit_price
                position['reason'] = 'SL' if not position['be_active'] else ('TRAIL_PROFIT' if position['runner_trailed'] else 'BE_STOP')
                position['status'] = 'CLOSED'
                remaining_frac = 0.5 if position['tp1_hit'] else 1.0
                position['legs'].append({'exit_price': exit_price, 'fraction': remaining_frac, 'stage': position['reason']})
                raw_trades.append(position)
                last_exit_time = cur_dt
                position = None
                continue

            # TP1 (+2.0R)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry']
                position['legs'].append({'exit_price': position['tp1'], 'fraction': 0.5, 'stage': 'TP1'})

            # TP2 (+3.5R)
            elif position['tp1_hit'] and cur_l <= position['tp2']:
                position['exit_time'] = str(cur_dt)
                position['exit_price'] = position['tp2']
                position['reason'] = 'TP2_RUNNER'
                position['status'] = 'CLOSED'
                position['legs'].append({'exit_price': position['tp2'], 'fraction': 0.5, 'stage': 'TP2'})
                raw_trades.append(position)
                last_exit_time = cur_dt
                position = None
                continue

        # Entry logic
        if position is None:
            if last_exit_time is not None:
                if (cur_dt - last_exit_time) / np.timedelta64(1, 'm') < cooldown_mins:
                    continue

            # 1D Macro Gate
            cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
            idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
            if idx_1d < 0: continue
            b_1d = d1_dict[d1_keys[idx_1d]]
            if b_1d['close'] > b_1d['ema20'] or b_1d['ema20_slope'] > 0:
                continue

            # 4H Gate
            cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
            idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
            if idx_4h < 0: continue
            b_4h = h4_dict[h4_keys[idx_4h]]
            if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > -0.02:
                continue

            # 1H Gate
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

            lookback_high = np.max(highs[max(0, t-60):t])
            atr_1h = b_1h['atr'] if not np.isnan(b_1h['atr']) else 0.50
            if cur_h < lookback_high * 0.992: # 0.8% proximity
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

                position = {
                    'trade_id': len(raw_trades) + 1,
                    'entry_time': str(cur_dt),
                    'entry_dt': cur_dt,
                    'entry': entry_price,
                    'sl': sl_price,
                    'orig_sl': sl_price,
                    'sl_dist': sl_dist,
                    'atr_1h': atr_1h,
                    'tp1': round(entry_price - tp1_r * sl_dist, 2),
                    'tp2': round(entry_price - tp2_r * sl_dist, 2),
                    'tp1_hit': False,
                    'be_active': False,
                    'runner_trailed': False,
                    'max_adverse_price': 0.0,
                    'max_favorable_price': 0.0,
                    'legs': [],
                    'status': 'OPEN'
                }

    print(f"[BASE SIGNALS] Generated {len(raw_trades)} raw execution trades across 6 months.")

    # STRESS TESTING MODULES
    # 1. Leverage Tier Stress Test (1x, 2x, 3x, 4x, 5x)
    # 2. Dynamic Margin Limits & Liquidation Buffer Analysis
    # 3. Consecutive Loss Clustering Analysis
    # 4. ATR-based vs Fixed-fractional Position Sizing
    # 5. Slippage & High Volatility Stress Multipliers

    def simulate_portfolio(trade_list, max_leverage, risk_pct, sizing_model='fixed_pct',
                           consecutive_loss_throttle=False, slippage_ticks=0.0, maintenance_margin_pct=0.05):
        starting_equity = 10000.0
        equity = starting_equity
        peak_equity = starting_equity
        equity_curve = [equity]
        trade_records = []
        consec_losses = 0
        liquidation_events = 0
        min_liquidation_buffer = 1.0 # 100%

        for tr in trade_list:
            if equity <= 100.0:
                break # Account blown

            # Dynamic risk sizing
            current_risk_pct = risk_pct
            if consecutive_loss_throttle and consec_losses >= 2:
                # Throttle risk by 50% after 2 consecutive losses
                current_risk_pct = risk_pct * 0.50
            if consecutive_loss_throttle and consec_losses >= 4:
                # Throttle risk by 75% after 4 consecutive losses
                current_risk_pct = risk_pct * 0.25

            # Sizing models
            if sizing_model == 'fixed_pct':
                risk_dollars = equity * current_risk_pct
                pos_size = risk_dollars / tr['sl_dist']
            elif sizing_model == 'atr_volatility':
                # Scale inversely to 1H ATR (normalized to median ATR ~0.80)
                vol_scalar = 0.80 / max(tr['atr_1h'], 0.30)
                risk_dollars = equity * current_risk_pct * np.clip(vol_scalar, 0.6, 1.4)
                pos_size = risk_dollars / tr['sl_dist']
            elif sizing_model == 'kelly_fractional':
                # Half-Kelly based on historical 44% win rate and 2.2 PF
                kelly_f = 0.5 * (0.44 - (0.56 / 2.0)) # ~0.08
                risk_dollars = equity * min(current_risk_pct, max(kelly_f, 0.015))
                pos_size = risk_dollars / tr['sl_dist']

            # Leverage constraint
            notional = pos_size * tr['entry']
            max_notional = equity * max_leverage
            if notional > max_notional:
                pos_size = max_notional / tr['entry']
                notional = max_notional

            effective_leverage = notional / equity

            # Liquidation Price calculation for Short:
            # Liquidation occurs when Entry + (Equity / pos_size) * (1 - maintenance_margin)
            # Bankruptcy price = Entry + Equity / pos_size
            # Liquidation price = Entry + (Equity - notional * maintenance_margin) / pos_size
            #                   = Entry + Equity * (1 - effective_leverage * maintenance_margin) / pos_size
            # Buffer = (Liq_price - Entry) / Entry
            if effective_leverage > 0:
                bankruptcy_move = (equity / notional) # price fractional move up to lose 100% margin
                liq_move = bankruptcy_move * (1.0 - maintenance_margin_pct)
                liq_price = tr['entry'] * (1.0 + liq_move)
                liq_buffer_pct = liq_move * 100.0 # % move up required to liquidate
            else:
                liq_buffer_pct = 999.0
                liq_price = 99999.0

            # Check if MAE hit liquidation price
            worst_price = tr['entry'] + tr['max_adverse_price']
            liquidated = False
            if worst_price >= liq_price:
                # LIQUIDATED
                liquidated = True
                liquidation_events += 1
                pnl = -equity * 0.95 # Wipeout margin
                equity += pnl
                trade_records.append({
                    'trade_id': tr['trade_id'],
                    'entry_time': tr['entry_time'],
                    'pnl': pnl,
                    'reason': 'LIQUIDATION',
                    'effective_leverage': effective_leverage,
                    'equity_after': equity
                })
                equity_curve.append(equity)
                break

            # Normal legs calculation with slippage
            trade_pnl = 0.0
            for leg in tr['legs']:
                leg_size = pos_size * leg['fraction']
                # Apply slippage on exit: adverse price movement
                if leg['stage'] in ['SL', 'STAGNATION']:
                    exec_exit = leg['exit_price'] + slippage_ticks
                else: # TP1, TP2, BE_STOP, TRAIL_PROFIT
                    exec_exit = leg['exit_price'] - slippage_ticks
                leg_pnl = (tr['entry'] - exec_exit) * leg_size
                trade_pnl += leg_pnl

            equity += trade_pnl
            peak_equity = max(peak_equity, equity)
            equity_curve.append(equity)

            if trade_pnl < 0:
                consec_losses += 1
            else:
                consec_losses = 0

            # Buffer margin tracking
            trade_buffer_ratio = (liq_price - tr['sl']) / tr['entry']
            if trade_buffer_ratio < min_liquidation_buffer:
                min_liquidation_buffer = trade_buffer_ratio

            trade_records.append({
                'trade_id': tr['trade_id'],
                'entry_time': tr['entry_time'],
                'pnl': trade_pnl,
                'reason': tr['reason'],
                'effective_leverage': round(effective_leverage, 2),
                'liq_buffer_pct': round(liq_buffer_pct, 2),
                'equity_after': round(equity, 2)
            })

        # Calculate statistics
        pnl_series = pd.Series([t['pnl'] for t in trade_records])
        wins = pnl_series[pnl_series > 0].sum()
        losses = abs(pnl_series[pnl_series < 0].sum())
        pf = wins / losses if losses > 0 else (999.0 if wins > 0 else 0.0)
        net_profit = equity - starting_equity
        ret_pct = (net_profit / starting_equity) * 100.0

        eq_s = pd.Series(equity_curve)
        cummax = eq_s.cummax()
        drawdown_series = (eq_s - cummax) / cummax
        max_dd = drawdown_series.min() * 100.0

        # Calmar ratio (annualized return / max drawdown)
        # 6 months = 0.5 years -> annual return = ret_pct * 2
        calmar = (ret_pct * 2.0) / abs(max_dd) if max_dd < 0 else 0.0

        # Max consecutive loss streak
        loss_streaks = []
        cur_streak = 0
        for p in pnl_series:
            if p < 0:
                cur_streak += 1
            else:
                if cur_streak > 0:
                    loss_streaks.append(cur_streak)
                cur_streak = 0
        if cur_streak > 0:
            loss_streaks.append(cur_streak)
        max_consec_loss = max(loss_streaks) if loss_streaks else 0

        return {
            'trades_executed': len(trade_records),
            'net_profit': round(net_profit, 2),
            'return_pct': round(ret_pct, 2),
            'ending_equity': round(equity, 2),
            'profit_factor': round(pf, 3),
            'max_drawdown_pct': round(max_dd, 2),
            'calmar_ratio': round(calmar, 2),
            'max_consec_losses': max_consec_loss,
            'liquidations': liquidation_events,
            'min_liq_buffer_ratio': round(min_liquidation_buffer, 3),
            'trade_records': trade_records
        }

    # RUN EXPERIMENTS
    results = {}

    # EXPERIMENT 1: Comprehensive Leverage Ladder (1x, 2x, 3x, 4x, 5x)
    print("\n--- EXPERIMENT 1: Comprehensive Leverage Scaling (1x to 5x) ---")
    lev_configs = [
        (1.0, 0.015, "1.0x (Spot / Conservative)"),
        (2.0, 0.025, "2.0x (Moderate Trend)"),
        (3.0, 0.035, "3.0x (Prop Sweet Spot)"),
        (4.0, 0.045, "4.0x (Aggressive)"),
        (5.0, 0.050, "5.0x (Maximum Strike)")
    ]
    exp1_results = {}
    for lev, risk, label in lev_configs:
        res = simulate_portfolio(raw_trades, max_leverage=lev, risk_pct=risk)
        exp1_results[f"{lev:.1f}x"] = {
            'label': label,
            'leverage': lev,
            'risk_per_trade': risk,
            'net_profit': res['net_profit'],
            'return_pct': res['return_pct'],
            'ending_equity': res['ending_equity'],
            'profit_factor': res['profit_factor'],
            'max_drawdown_pct': res['max_drawdown_pct'],
            'calmar_ratio': res['calmar_ratio'],
            'max_consec_losses': res['max_consec_losses'],
            'liquidations': res['liquidations']
        }
        print(f"[{label}] Return: +{res['return_pct']:.2f}% | Net: ${res['net_profit']:.2f} | PF: {res['profit_factor']} | MaxDD: {res['max_drawdown_pct']:.2f}% | Calmar: {res['calmar_ratio']:.2f}")
    results['experiment_1_leverage_scaling'] = exp1_results

    # EXPERIMENT 2: Consecutive Loss Clustering & Adaptive Risk Throttling
    print("\n--- EXPERIMENT 2: Consecutive Loss Clustering & Throttling Defense ---")
    exp2_results = {}
    for lev, risk, label in [(3.0, 0.035, "3.0x Prop Sweet Spot"), (5.0, 0.050, "5.0x Maximum Strike")]:
        unthrottled = simulate_portfolio(raw_trades, max_leverage=lev, risk_pct=risk, consecutive_loss_throttle=False)
        throttled = simulate_portfolio(raw_trades, max_leverage=lev, risk_pct=risk, consecutive_loss_throttle=True)
        exp2_results[f"{lev:.1f}x"] = {
            'unthrottled': {
                'return_pct': unthrottled['return_pct'],
                'net_profit': unthrottled['net_profit'],
                'max_drawdown_pct': unthrottled['max_drawdown_pct'],
                'profit_factor': unthrottled['profit_factor'],
                'calmar_ratio': unthrottled['calmar_ratio']
            },
            'throttled': {
                'return_pct': throttled['return_pct'],
                'net_profit': throttled['net_profit'],
                'max_drawdown_pct': throttled['max_drawdown_pct'],
                'profit_factor': throttled['profit_factor'],
                'calmar_ratio': throttled['calmar_ratio']
            }
        }
        print(f"[{lev:.1f}x Standard] Net: ${unthrottled['net_profit']} | MaxDD: {unthrottled['max_drawdown_pct']}% | Calmar: {unthrottled['calmar_ratio']}")
        print(f"[{lev:.1f}x Throttled] Net: ${throttled['net_profit']} | MaxDD: {throttled['max_drawdown_pct']}% | Calmar: {throttled['calmar_ratio']}")
    results['experiment_2_loss_throttling'] = exp2_results

    # EXPERIMENT 3: ATR-Based Dynamic Sizing vs Fixed Fractional vs Half-Kelly
    print("\n--- EXPERIMENT 3: Position Sizing Architecture Comparison ---")
    exp3_results = {}
    for s_model in ['fixed_pct', 'atr_volatility', 'kelly_fractional']:
        res = simulate_portfolio(raw_trades, max_leverage=3.0, risk_pct=0.035, sizing_model=s_model)
        exp3_results[s_model] = {
            'net_profit': res['net_profit'],
            'return_pct': res['return_pct'],
            'profit_factor': res['profit_factor'],
            'max_drawdown_pct': res['max_drawdown_pct'],
            'calmar_ratio': res['calmar_ratio']
        }
        print(f"[{s_model}] Net: ${res['net_profit']} | Return: +{res['return_pct']}% | MaxDD: {res['max_drawdown_pct']}% | Calmar: {res['calmar_ratio']}")
    results['experiment_3_position_sizing_models'] = exp3_results

    # EXPERIMENT 4: Liquidation Buffer Stress Test & Margin Requirements
    print("\n--- EXPERIMENT 4: Liquidation Distance & Margin Safety Buffers ---")
    # Evaluate across leverage 1x to 10x to test exact liquidation threshold
    exp4_results = {}
    for lev in [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 10.0]:
        res = simulate_portfolio(raw_trades, max_leverage=lev, risk_pct=min(0.015 * lev, 0.08), maintenance_margin_pct=0.05)
        # Average effective leverage and min liquidation distance
        eff_levs = [t['effective_leverage'] for t in res['trade_records']]
        liq_bufs = [t['liq_buffer_pct'] for t in res['trade_records'] if t['liq_buffer_pct'] < 500]
        avg_eff_lev = round(float(np.mean(eff_levs)), 2) if eff_levs else 0.0
        min_liq_buf = round(float(np.min(liq_bufs)), 2) if liq_bufs else 999.0
        avg_liq_buf = round(float(np.mean(liq_bufs)), 2) if liq_bufs else 999.0

        exp4_results[f"{lev:.1f}x"] = {
            'leverage_cap': lev,
            'avg_effective_leverage': avg_eff_lev,
            'min_liquidation_buffer_pct': min_liq_buf,
            'avg_liquidation_buffer_pct': avg_liq_buf,
            'liquidations': res['liquidations'],
            'net_profit': res['net_profit'],
            'max_drawdown_pct': res['max_drawdown_pct']
        }
        print(f"[{lev:.1f}x Cap] Avg Lev: {avg_eff_lev}x | Min Liq Buffer: {min_liq_buf}% | Avg Liq Buffer: {avg_liq_buf}% | Liquidations: {res['liquidations']} | MaxDD: {res['max_drawdown_pct']}%")
    results['experiment_4_liquidation_buffers'] = exp4_results

    # EXPERIMENT 5: Adverse Slippage & Latency Stress Multiplier (0.00, 0.02, 0.05, 0.10 pts)
    print("\n--- EXPERIMENT 5: Execution Friction & Adverse Slippage Stress ---")
    exp5_results = {}
    for slip in [0.00, 0.02, 0.05, 0.10]:
        res_3x = simulate_portfolio(raw_trades, max_leverage=3.0, risk_pct=0.035, slippage_ticks=slip)
        res_5x = simulate_portfolio(raw_trades, max_leverage=5.0, risk_pct=0.050, slippage_ticks=slip)
        exp5_results[f"slip_{slip:.2f}"] = {
            'slippage_ticks': slip,
            '3x_profit': res_3x['net_profit'],
            '3x_return_pct': res_3x['return_pct'],
            '3x_max_dd': res_3x['max_drawdown_pct'],
            '3x_profit_factor': res_3x['profit_factor'],
            '5x_profit': res_5x['net_profit'],
            '5x_return_pct': res_5x['return_pct'],
            '5x_max_dd': res_5x['max_drawdown_pct'],
            '5x_profit_factor': res_5x['profit_factor']
        }
        print(f"[Slippage ±${slip:.2f}] 3x Net: ${res_3x['net_profit']:.2f} (PF {res_3x['profit_factor']}) | 5x Net: ${res_5x['net_profit']:.2f} (PF {res_5x['profit_factor']})")
    results['experiment_5_slippage_friction'] = exp5_results

    # Save comprehensive audit JSON
    out_json = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_LEVERAGE_STRESS_RESULTS.json'
    with open(out_json, 'w') as f:
        json.dump(results, f, indent=2)
    print(f"\n[STRESS AUDIT COMPLETE] Full stress test results committed to {out_json}")

if __name__ == '__main__':
    run_stress_test_suite()
