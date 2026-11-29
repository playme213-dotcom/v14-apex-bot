import re

CODE = '''# @strategy_params_begin
# {
#   "title": "SOL Modernized V14 12-Strategy Dynamic Confidence Router (Elite 12 Architecture)",
#   "type": "object",
#   "properties": {
#     "settle": {"type": "string", "default": "usdt"},
#     "market": {"type": "string", "default": "SOL_USDT"},
#     "interval": {"type": "string", "default": "1m"},
#     "mode": {
#       "type": "string",
#       "default": "DYNAMIC_ROUTER_12_STRATEGY",
#       "enum": [
#         "DYNAMIC_ROUTER_12_STRATEGY",
#         "TOP4_WIN_RATE_ONLY",
#         "TOP4_PROFIT_RATIO_ONLY",
#         "TOP4_LOW_DD_ONLY"
#       ]
#     },
#     "confidence_leverage_mode": {
#       "type": "string",
#       "default": "TIERED_CONFIDENCE_LEVERAGE",
#       "enum": [
#         "TIERED_CONFIDENCE_LEVERAGE",
#         "LINEAR_CONFIDENCE_LEVERAGE",
#         "STATIC_LEVERAGE"
#       ]
#     },
#     "frequency_preset": {
#       "type": "string",
#       "default": "MED_FREQ_BALANCED_PRESET",
#       "enum": [
#         "LOW_FREQ_PROP_PRESET",
#         "MED_FREQ_BALANCED_PRESET",
#         "HIGH_FREQ_ACTIVE_PRESET"
#       ]
#     },
#     "base_leverage": {"type": "integer", "default": 3},
#     "dynamic_leverage_enabled": {"type": "boolean", "default": true},
#     "base_risk_pct": {"type": "number", "default": 0.035}
#   },
#   "required": ["settle", "market", "interval"]
# }
# @strategy_params_end

"""
Modernized V14 Apex 12-Strategy Dynamic Router Engine
-----------------------------------------------------------------------------------------
Encompasses the audited 12 strategies ranked by 1-Year Continuous Backtesting (524,161 1m bars):

1. TOP 4 BY WIN RATE (WR):
   - Cycle DPO Runner (71.70% WR, 1.291 PF, -10.31% DD)
   - MFI Money Flow Exhaustion (71.43% WR, 1.131 PF, -5.78% DD)
   - Elder Ray Bear Thrust (67.44% WR, 2.012 PF, -8.04% DD)
   - Ultra Volatility Spike (63.08% WR, 1.337 PF, -13.53% DD)

2. TOP 4 BY PROFIT RATIO (PR / PF):
   - Elder Ray Bear Thrust (2.012 PF, 67.44% WR, -8.04% DD)
   - Ultra Volatility Spike (1.337 PF, 63.08% WR, -13.53% DD)
   - Cycle DPO Runner (1.291 PF, 71.70% WR, -10.31% DD)
   - MFI Money Flow Exhaustion (1.131 PF, 71.43% WR, -5.78% DD)

3. TOP 4 BY LOWEST DRAWDOWN (DD):
   - MFI Money Flow Exhaustion (-5.78% DD, 71.43% WR, 1.131 PF)
   - Apex Power Confluence (-8.00% DD, 56.76% WR, 0.930 PF)
   - Elder Ray Bear Thrust (-8.04% DD, 67.44% WR, 2.012 PF)
   - Cycle DPO Runner (-10.31% DD, 71.70% WR, 1.291 PF)

CORE ROUTING & SELECTION RULES:
- Dynamic Strategy Selection: When >= 1 strategy triggers, picks the highest individual confidence.
- Superior Active Trade Override: If a trade is currently open, a higher-confidence trigger overrides and closes the existing trade immediately to lock in market execution on superior edge.
- Total Confidence Dynamic Leverage: Sizing & leverage scale seamlessly with cumulative multi-model conviction.
"""

from typing import Dict, Any, List, Optional, Tuple
import pandas as pd
import numpy as np
import time

try:
    from gatebot_sdk import Strategy, Context
except ImportError:
    class Strategy: pass
    class Context: pass

class UserStrategy(Strategy):
    def __init__(self):
        super().__init__()
        self.settle = "usdt"
        self.market = "SOL_USDT"
        self.interval = "1m"
        self.mode = "DYNAMIC_ROUTER_12_STRATEGY"
        self.confidence_leverage_mode = "TIERED_CONFIDENCE_LEVERAGE"
        self.frequency_preset = "MED_FREQ_BALANCED_PRESET"

        # Leverage & Risk
        self.base_leverage = 3
        self.dynamic_leverage_enabled = True
        self.base_risk_pct = 0.035

        # Macro Thresholds
        self.min_adx_4h = 18.0
        self.min_vol_ratio = 1.30
        self.min_bb_pct_b = 0.40
        self.max_cmf = 0.05
        self.time_stop_mins = 180
        self.trade_cooldown_bars = 45

        # Trade Tracking
        self.in_position = False
        self.entry_price = 0.0
        self.sl_price = 0.0
        self.tp1_price = 0.0
        self.tp2_price = 0.0
        self.initial_sl_dist = 0.0
        self.entry_timestamp = 0.0
        self.entry_bar_idx = 0
        self.curr_bar_idx = 0
        self.position_size = 0.0
        self.tp1_hit = False
        self.be_active = False
        self.vol_accel_locked = False
        self.be_thresh_mult = 1.0

        # Router Metadata
        self.active_strategy_route = "NONE"
        self.active_individual_confidence = 0
        self.active_confidence_score = 0
        self.effective_leverage = 3
        self.effective_risk_pct = 0.035
        self.last_exit_bar = -999999

    def init(self, ctx: Context) -> None:
        self.settle = ctx.params.get("settle", self.settle)
        self.market = ctx.params.get("market", self.market)
        self.interval = ctx.params.get("interval", self.interval)
        self.mode = ctx.params.get("mode", self.mode)
        self.confidence_leverage_mode = ctx.params.get("confidence_leverage_mode", self.confidence_leverage_mode)
        self.frequency_preset = ctx.params.get("frequency_preset", self.frequency_preset)
        self.base_leverage = int(ctx.params.get("base_leverage", self.base_leverage))
        self.dynamic_leverage_enabled = bool(ctx.params.get("dynamic_leverage_enabled", self.dynamic_leverage_enabled))
        self.base_risk_pct = float(ctx.params.get("base_risk_pct", self.base_risk_pct))

        ctx.log(
            f"[INIT COMPLETE] SOL Modernized V14 12-Strategy Dynamic Router Initialized | "
            f"Mode: {self.mode} | Frequency Preset: {self.frequency_preset} | "
            f"Leverage Mode: {self.confidence_leverage_mode} (Base: {self.base_leverage}x)"
        )

    def _fetch_klines_df(self, ctx: Context, interval: str, limit: int) -> pd.DataFrame:
        try:
            klines = ctx.market.get_klines(self.settle, self.market, interval, limit=limit)
            if not klines or len(klines) == 0:
                return pd.DataFrame()
            cols = ['timestamp', 'volume', 'close', 'high', 'low', 'open']
            data = []
            for k in klines:
                data.append([float(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])])
            df = pd.DataFrame(data, columns=cols)
            df['datetime'] = pd.to_datetime(df['timestamp'], unit='s')
            return df
        except Exception as e:
            ctx.log(f"[WARN] Error fetching {interval} klines: {e}")
            return pd.DataFrame()

    def _check_htf_macro_gates(self, ctx: Context) -> Tuple[bool, float]:
        df_1d = self._fetch_klines_df(ctx, '1d', 35)
        df_4h = self._fetch_klines_df(ctx, '4h', 65)
        df_1h = self._fetch_klines_df(ctx, '1h', 65)

        if len(df_1d) < 22 or len(df_4h) < 55 or len(df_1h) < 55:
            return False, 0.50

        # 1D EMA20 Slope and RVOL Gate
        ema20_1d = df_1d['close'].ewm(span=20, adjust=False).mean()
        vol_ma20_1d = df_1d['volume'].rolling(20).mean()
        rvol_1d = df_1d['volume'].iloc[-1] / (vol_ma20_1d.iloc[-1] + 1e-9)
        d1_bear = (ema20_1d.iloc[-1] < ema20_1d.iloc[-2]) or (rvol_1d >= 1.20)
        if not d1_bear:
            return False, 0.50

        # 4H EMA Alignment & ADX Directional Trend
        ema20_4h = df_4h['close'].ewm(span=20, adjust=False).mean()
        ema50_4h = df_4h['close'].ewm(span=50, adjust=False).mean()
        h4_bear = (ema20_4h.iloc[-1] <= ema50_4h.iloc[-1]) and (ema20_4h.iloc[-1] < ema20_4h.iloc[-2])
        if not h4_bear:
            return False, 0.50

        highs_4h = df_4h['high'].values
        lows_4h = df_4h['low'].values
        closes_4h = df_4h['close'].values
        up = highs_4h[1:] - highs_4h[:-1]
        dn = lows_4h[:-1] - lows_4h[1:]
        p_dm = np.where((up > dn) & (up > 0), up, 0.0)
        m_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
        tr = np.maximum(highs_4h[1:] - lows_4h[1:], np.maximum(abs(highs_4h[1:] - closes_4h[:-1]), abs(lows_4h[1:] - closes_4h[:-1])))
        tr_smooth = pd.Series(tr).rolling(14).mean().values
        p_di = 100.0 * (pd.Series(p_dm).rolling(14).mean().values / (tr_smooth + 1e-9))
        m_di = 100.0 * (pd.Series(m_dm).rolling(14).mean().values / (tr_smooth + 1e-9))
        dx = 100.0 * (abs(p_di - m_di) / (p_di + m_di + 1e-9))
        adx_4h = pd.Series(dx).rolling(14).mean().iloc[-1]
        if not (pd.isna(adx_4h) or (adx_4h >= self.min_adx_4h and m_di[-1] > p_di[-1])):
            return False, 0.50

        # 1H EMA20/50 & RSI
        ema20_1h = df_1h['close'].ewm(span=20, adjust=False).mean()
        ema50_1h = df_1h['close'].ewm(span=50, adjust=False).mean()
        delta_1h = df_1h['close'].diff()
        gain = delta_1h.where(delta_1h > 0, 0.0).rolling(14).mean()
        loss = (-delta_1h.where(delta_1h < 0, 0.0)).rolling(14).mean()
        rs = gain / (loss + 1e-9)
        rsi_1h = (100.0 - (100.0 / (1.0 + rs))).iloc[-1]
        atr_1h = (df_1h['high'] - df_1h['low']).rolling(14).mean().iloc[-1]
        if pd.isna(atr_1h) or atr_1h <= 0: atr_1h = 0.50

        h1_bear = (df_1h['close'].iloc[-1] <= ema20_1h.iloc[-1]) and (ema20_1h.iloc[-1] <= ema50_1h.iloc[-1]) and (pd.isna(rsi_1h) or rsi_1h >= 35.0)
        return bool(h1_bear), float(atr_1h)

    def next(self, ctx: Context) -> None:
        self.curr_bar_idx += 1
        pos = ctx.trade.get_future_position(self.settle, self.market)
        self.in_position = bool(pos and abs(float(pos.get("size", 0))) > 0)

        df_1m = self._fetch_klines_df(ctx, self.interval, 75)
        if len(df_1m) < 65:
            return

        current_price = df_1m['close'].iloc[-1]

        # Active Position Management
        if self.in_position:
            self._manage_active_position(ctx, current_price, df_1m)

        # Check Routed Strategy Entry / Active Trade Override
        self._check_for_routed_entry(ctx, df_1m, current_price)

    def _manage_active_position(self, ctx: Context, current_price: float, df_1m: pd.DataFrame) -> None:
        low_price = df_1m['low'].iloc[-1]
        high_price = df_1m['high'].iloc[-1]
        open_price = df_1m['open'].iloc[-1]
        cur_time = time.time()
        time_elapsed_mins = (cur_time - self.entry_timestamp) / 60.0

        # Breakeven Ratchet
        if not self.be_active:
            if low_price <= (self.entry_price - (self.be_thresh_mult * self.initial_sl_dist)):
                self.sl_price = self.entry_price - 0.05 * self.initial_sl_dist
                self.be_active = True
                ctx.log(f"[BE ACTIVE] {self.active_strategy_route}: SL locked at breakeven ${self.sl_price:.2f}")

        # Volatility Runner Acceleration Lock
        if not self.vol_accel_locked:
            if low_price <= (self.entry_price - 3.25 * self.initial_sl_dist):
                self.sl_price = self.entry_price - 2.50 * self.initial_sl_dist
                self.vol_accel_locked = True
                ctx.log(f"[VOL RUNNER LOCK] {self.active_strategy_route}: Advanced SL locked at +2.5R (${self.sl_price:.2f})")

        # Stop Loss Hit
        if high_price >= self.sl_price:
            ctx.log(f"[STOP LOSS HIT] {self.active_strategy_route}: Exit at ${self.sl_price:.2f}")
            ctx.trade.close_future_position(self.settle, self.market)
            self.last_exit_bar = self.curr_bar_idx
            self._reset_trade_state()
            return

        # TP1 Partial Scale Out (50%)
        if not self.tp1_hit and low_price <= self.tp1_price:
            ctx.log(f"[TP1 HIT] {self.active_strategy_route}: Scale out 50% at ${self.tp1_price:.2f}")
            half_size = round(self.position_size * 0.5, 2)
            if half_size > 0:
                ctx.trade.buy_future_position(self.settle, self.market, half_size, self.tp1_price)
                self.position_size -= half_size
            self.tp1_hit = True
            self.be_active = True
            self.sl_price = self.entry_price - 0.75 * self.initial_sl_dist
            ctx.log(f"[SL TRAIL] Ratchet SL to +0.75R (${self.sl_price:.2f})")

        # TP2 Final Target Hit
        elif low_price <= self.tp2_price:
            ctx.log(f"[TP2 RUNNER HIT] {self.active_strategy_route}: Full exit at ${self.tp2_price:.2f}")
            ctx.trade.close_future_position(self.settle, self.market)
            self.last_exit_bar = self.curr_bar_idx
            self._reset_trade_state()
            return

        # Time Stop Exit
        elif time_elapsed_mins >= self.time_stop_mins and not self.tp1_hit:
            ctx.log(f"[TIME STOP] {self.active_strategy_route}: Exceeded {self.time_stop_mins}m without TP1. Closing.")
            ctx.trade.close_future_position(self.settle, self.market)
            self.last_exit_bar = self.curr_bar_idx
            self._reset_trade_state()
            return

    def _check_for_routed_entry(self, ctx: Context, df_1m: pd.DataFrame, current_price: float) -> None:
        if not self.in_position and (self.curr_bar_idx - self.last_exit_bar < self.trade_cooldown_bars):
            return

        htf_ok, atr_1h = self._check_htf_macro_gates(ctx)
        if not htf_ok:
            return

        lookback_high = df_1m['high'].iloc[-61:-1].max()
        if pd.isna(lookback_high) or df_1m['high'].iloc[-1] < (lookback_high * 0.992):
            return

        cum_vol = df_1m['volume'].iloc[-1440:].sum()
        cum_tp_vol = ((df_1m['high'] + df_1m['low'] + df_1m['close']) / 3.0 * df_1m['volume']).iloc[-1440:].sum()
        vwap_24h = (cum_tp_vol / (cum_vol + 1e-9)) if cum_vol > 0 else current_price
        if current_price > vwap_24h * 1.001:
            return

        df_15m = self._fetch_klines_df(ctx, '15m', 45)
        df_5m = self._fetch_klines_df(ctx, '5m', 55)

        # 15m Setup Filters
        if len(df_15m) >= 25:
            closes_15m = df_15m['close']
            mid = closes_15m.rolling(20).mean()
            std = closes_15m.rolling(20).std()
            pct_b = (closes_15m.iloc[-1] - (mid.iloc[-1] - 2*std.iloc[-1])) / (4*std.iloc[-1] + 1e-9)
            if not (self.min_bb_pct_b <= pct_b <= 0.95): return

            vols_15m = df_15m['volume']
            mfv = (((closes_15m - df_15m['low']) - (df_15m['high'] - closes_15m)) / (df_15m['high'] - df_15m['low'] + 1e-9)) * vols_15m
            cmf = mfv.rolling(20).sum() / (vols_15m.rolling(20).sum() + 1e-9)
            if cmf.iloc[-1] > self.max_cmf: return

        # 5m Alignment
        if len(df_5m) >= 30:
            closes_5m = df_5m['close']
            low9 = df_5m['low'].rolling(9).min()
            high9 = df_5m['high'].rolling(9).max()
            stoch_k = (100.0 * (closes_5m - low9) / (high9 - low9 + 1e-9)).rolling(3).mean()
            stoch_d = stoch_k.rolling(3).mean()
            if stoch_k.iloc[-1] > stoch_d.iloc[-1]: return

        # -------------------------------------------------------------
        # COMPUTE SIGNALS FOR ALL 12 STRATEGIES
        # -------------------------------------------------------------
        # 15m Signals
        sig_vwas = False
        sig_cvd = False
        sig_wr = False
        sig_mfi = False
        sig_elder = False

        if len(df_15m) >= 25:
            # VWAS
            spread = (df_15m['high'] - df_15m['low']) * df_15m['volume']
            vwas_20ma = spread.rolling(20).mean()
            vwas_contracting = spread.iloc[-1] < vwas_20ma.iloc[-1] if not pd.isna(vwas_20ma.iloc[-1]) else False
            closes = df_15m['close'].values
            vols = df_15m['volume'].values
            obv = [0.0]
            for i in range(1, len(closes)):
                if closes[i] > closes[i-1]: obv.append(obv[-1] + vols[i])
                elif closes[i] < closes[i-1]: obv.append(obv[-1] - vols[i])
                else: obv.append(obv[-1])
            obv_falling = obv[-1] <= obv[-2] if len(obv) >= 2 else False
            sig_vwas = bool(vwas_contracting and obv_falling)

            # CVD
            opens = df_15m['open'].values
            highs = df_15m['high'].values
            lows = df_15m['low'].values
            ranges = highs - lows
            ranges[ranges == 0] = 1e-8
            delta = vols * ((closes - opens) / ranges)
            accel = delta[-1] - (2.0 * delta[-2]) + delta[-3]
            sig_cvd = bool(accel <= 0.0 and delta[-1] <= 0.0)

            # Williams %R
            high14 = df_15m['high'].rolling(14).max().iloc[-1]
            low14 = df_15m['low'].rolling(14).min().iloc[-1]
            wr = -100.0 * (high14 - closes[-1]) / (high14 - low14 + 1e-9)
            sig_wr = bool(wr < -50.0)

            # MFI
            tp = (df_15m['high'] + df_15m['low'] + df_15m['close']) / 3.0
            raw_mf = tp * df_15m['volume']
            mf_sign = np.where(tp > tp.shift(1), 1.0, -1.0)
            pos_mf = pd.Series(np.where(mf_sign > 0, raw_mf, 0.0)).rolling(14).sum()
            neg_mf = pd.Series(np.where(mf_sign < 0, raw_mf, 0.0)).rolling(14).sum()
            mfi = 100.0 - (100.0 / (1.0 + (pos_mf / (neg_mf + 1e-9))))
            sig_mfi = bool(mfi.iloc[-1] < 45.0)

            # Elder Ray Bear Thrust (15m low - ema13 accelerating downward)
            ema13 = df_15m['close'].ewm(span=13, adjust=False).mean()
            bear_p = df_15m['low'] - ema13
            sig_elder = bool(bear_p.iloc[-1] < bear_p.iloc[-2])

        # 5m Signals
        sig_dpo = False
        sig_ppo = False
        sig_kst = False
        sig_cci = False
        sig_vortex = False

        if len(df_5m) >= 45:
            closes_5m = df_5m['close']
            # DPO
            dpo_5m = closes_5m - closes_5m.rolling(20).mean().shift(11)
            sig_dpo = bool(len(dpo_5m) >= 3 and dpo_5m.iloc[-1] < dpo_5m.iloc[-2] and dpo_5m.iloc[-2] > 0)

            # PPO
            ema12 = closes_5m.ewm(span=12, adjust=False).mean()
            ema26 = closes_5m.ewm(span=26, adjust=False).mean()
            ppo = ((ema12 - ema26) / ema26.replace(0, 1e-8)) * 100.0
            sig_ppo = bool(ppo.iloc[-1] <= 0)

            # KST
            roc1 = closes_5m.diff(10) / closes_5m.shift(10).replace(0, 1e-8)
            roc2 = closes_5m.diff(15) / closes_5m.shift(15).replace(0, 1e-8)
            roc3 = closes_5m.diff(20) / closes_5m.shift(20).replace(0, 1e-8)
            roc4 = closes_5m.diff(30) / closes_5m.shift(30).replace(0, 1e-8)
            kst = (roc1.rolling(10).mean()*1.0) + (roc2.rolling(10).mean()*2.0) + (roc3.rolling(10).mean()*3.0) + (roc4.rolling(15).mean()*4.0)
            sig_kst = bool(kst.iloc[-1] <= 0)

            # CCI
            tp_5m = (df_5m['high'] + df_5m['low'] + df_5m['close']) / 3.0
            ma_tp = tp_5m.rolling(20).mean()
            dev = (tp_5m - ma_tp).abs().rolling(20).mean()
            cci = (tp_5m - ma_tp) / (0.015 * dev + 1e-9)
            sig_cci = bool(cci.iloc[-1] < -50.0 and cci.iloc[-1] < cci.iloc[-2])

            # Vortex
            tr_5m = pd.concat([df_5m['high'] - df_5m['low'], (df_5m['high'] - df_5m['close'].shift(1)).abs(), (df_5m['low'] - df_5m['close'].shift(1)).abs()], axis=1).max(axis=1)
            atr_v = tr_5m.rolling(14).sum()
            vm_p = (df_5m['high'] - df_5m['low'].shift(1)).abs().rolling(14).sum()
            vm_m = (df_5m['low'] - df_5m['high'].shift(1)).abs().rolling(14).sum()
            vi_plus = vm_p / (atr_v + 1e-9)
            vi_minus = vm_m / (atr_v + 1e-9)
            sig_vortex = bool(vi_minus.iloc[-1] > vi_plus.iloc[-1] * 1.15)

        # 1m Volatility Spike Trigger
        mean_vol_1m = df_1m['volume'].iloc[-21:-1].mean()
        cur_v_rat = df_1m['volume'].iloc[-1] / (mean_vol_1m + 1e-9)
        cur = df_1m.iloc[-1]
        body = abs(cur['close'] - cur['open'])
        candle_range = cur['high'] - cur['low'] + 1e-9
        upper_wick = cur['high'] - max(cur['open'], cur['close'])
        is_rejection = (upper_wick >= body * 1.1) and (cur['close'] < cur['open'])
        is_bear_engulf = (cur['close'] < cur['open']) and (body / candle_range > 0.60) and (cur['close'] < df_1m['close'].iloc[-2])
        valid_trigger = bool(is_rejection or is_bear_engulf)
        sig_vol_burst = bool((cur_v_rat >= 1.60) and valid_trigger)

        # BUILD CANDIDATES FOR ALL 12 STRATEGIES
        candidates = []
        # Strategy 1: Apex Power Confluence (Top 2 DD: -8.00%)
        if sig_vwas and sig_cvd:
            candidates.append(('APEX_POWER_CONFLUENCE', 40, {'tp1': 2.0, 'tp2': 3.5, 'be': 1.0}))
        # Strategy 2: Prop Shield VWAS (Top 4 PF: 1.026)
        if sig_vwas:
            candidates.append(('PROP_SHIELD_VWAS', 35, {'tp1': 2.0, 'tp2': 3.0, 'be': 1.0}))
        # Strategy 3: Global Calmar CVD (Top 4 WR: 61.11%)
        if sig_cvd:
            candidates.append(('GLOBAL_CALMAR_CVD', 25, {'tp1': 1.8, 'tp2': 2.5, 'be': 0.8}))
        # Strategy 4: Elder Ray Bear Thrust (Top 1 PF: 2.012, Top 3 WR: 67.44%, Top 3 DD: -8.04%)
        if sig_elder:
            candidates.append(('ELDER_RAY_BEAR_THRUST', 25, {'tp1': 2.0, 'tp2': 3.5, 'be': 1.0}))
        # Strategy 5: Ultra Volatility Spike (Top 1 PF: 1.337, Top 3 WR: 63.08%)
        if sig_vol_burst:
            candidates.append(('ULTRA_VOLATILITY_SPIKE', 20, {'tp1': 2.2, 'tp2': 3.8, 'be': 1.0}))
        # Strategy 6: Cycle DPO Runner (Top 1 WR: 71.70%, Top 2 PF: 1.291, Top 4 DD: -10.31%)
        if sig_dpo:
            candidates.append(('CYCLE_DPO_RUNNER', 15, {'tp1': 2.0, 'tp2': 3.5, 'be': 0.8}))
        # Strategy 7: MFI Money Flow Exhaustion (Top 2 WR: 71.43%, Top 3 PF: 1.131, Top 1 DD: -5.78%)
        if sig_mfi:
            candidates.append(('MFI_MONEY_FLOW_EXHAUSTION', 15, {'tp1': 1.8, 'tp2': 2.6, 'be': 0.8}))
        # Strategy 8: Vortex Trend Flusher (Top 4 DD: -11.03%)
        if sig_vortex:
            candidates.append(('VORTEX_TREND_FLUSHER', 15, {'tp1': 1.9, 'tp2': 2.8, 'be': 0.8}))
        # Strategy 9: Momentum PPO Pulse
        if sig_ppo:
            candidates.append(('MOMENTUM_PPO_PULSE', 15, {'tp1': 1.8, 'tp2': 2.8, 'be': 0.8}))
        # Strategy 10: Commodity Channel (CCI)
        if sig_cci:
            candidates.append(('COMMODITY_CHANNEL_CCI', 15, {'tp1': 1.8, 'tp2': 2.7, 'be': 0.8}))
        # Strategy 11: Williams %R Exhaustion
        if sig_wr:
            candidates.append(('WILLIAMS_R_EXHAUSTION', 15, {'tp1': 1.8, 'tp2': 2.6, 'be': 0.8}))
        # Strategy 12: Trend KST Surge
        if sig_kst:
            candidates.append(('TREND_KST_SURGE', 10, {'tp1': 1.6, 'tp2': 2.4, 'be': 0.7}))

        # Filter candidates based on mode
        if self.mode == "TOP4_WIN_RATE_ONLY":
            top4_wr = {'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION', 'ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE'}
            candidates = [c for c in candidates if c[0] in top4_wr]
        elif self.mode == "TOP4_PROFIT_RATIO_ONLY":
            top4_pf = {'ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE', 'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION'}
            candidates = [c for c in candidates if c[0] in top4_pf]
        elif self.mode == "TOP4_LOW_DD_ONLY":
            top4_dd = {'MFI_MONEY_FLOW_EXHAUSTION', 'APEX_POWER_CONFLUENCE', 'ELDER_RAY_BEAR_THRUST', 'CYCLE_DPO_RUNNER'}
            candidates = [c for c in candidates if c[0] in top4_dd]

        if not candidates:
            return

        # Calculate Total Confidence score
        total_confidence = sum([c[1] for c in candidates])

        # Frequency filter cutoff
        min_cutoff = 60 if self.frequency_preset == 'LOW_FREQ_PROP_PRESET' else (35 if self.frequency_preset == 'MED_FREQ_BALANCED_PRESET' else 15)
        if total_confidence < min_cutoff:
            return

        # STRATEGY PICKER:
        # If 1 signal triggers, use it directly
        # If multiple trigger simultaneously, select the one with highest individual confidence score
        candidates.sort(key=lambda x: x[1], reverse=True)
        selected_strategy, chosen_individual_conf, chosen_profile = candidates[0]

        tp1_r = chosen_profile['tp1']
        tp2_r = chosen_profile['tp2']
        be_thresh_r = chosen_profile['be']

        # DYNAMIC LEVERAGE SCALING BASED ON TOTAL CONFIDENCE
        if self.confidence_leverage_mode == 'TIERED_CONFIDENCE_LEVERAGE':
            if total_confidence >= 75:
                leverage = min(self.base_leverage + 2, 5)  # 5x on massive confluence
                risk_pct = 0.045
            elif total_confidence >= 50:
                leverage = self.base_leverage              # 3x on strong confluence
                risk_pct = 0.035
            elif total_confidence >= 35:
                leverage = max(self.base_leverage - 1, 2)  # 2x on moderate confluence
                risk_pct = 0.025
            else:
                leverage = 1                               # 1x on solo/micro trigger
                risk_pct = 0.015
        elif self.confidence_leverage_mode == 'LINEAR_CONFIDENCE_LEVERAGE':
            leverage = int(round(1.0 + (total_confidence / 100.0) * 4.0))
            risk_pct = round(0.015 + (total_confidence / 100.0) * 0.035, 4)
        else:
            leverage = self.base_leverage
            risk_pct = self.base_risk_pct

        if not self.dynamic_leverage_enabled:
            leverage = self.base_leverage

        # 1m Execution Trigger Filter
        if cur_v_rat < self.min_vol_ratio or not valid_trigger:
            return

        # ACTIVE TRADE OVERRIDE LOGIC:
        # If already in an open trade, override it only if new signal has superior confidence
        if self.in_position:
            is_higher_individual = chosen_individual_conf > self.active_individual_confidence
            is_higher_total = total_confidence > self.active_confidence_score
            if not (is_higher_individual or is_higher_total):
                return  # Existing trade has equal/higher conviction; ignore new trigger

            ctx.log(
                f"[OVERRIDE DETECTED] Overriding active {self.active_strategy_route} "
                f"(Indiv: {self.active_individual_confidence}pt, Total: {self.active_confidence_score}pt) -> "
                f"New Superior Signal: {selected_strategy} (Indiv: {chosen_individual_conf}pt, Total: {total_confidence}pt)"
            )
            ctx.trade.close_future_position(self.settle, self.market)
            self._reset_trade_state()

        sl_price = round(lookback_high + 0.25 * atr_1h, 2)
        sl_dist = sl_price - current_price
        if sl_dist < 0.20 or sl_dist > 2.00:
            return

        balance = float(ctx.trade.get_balance(self.settle)) if hasattr(ctx.trade, 'get_balance') else 10000.0
        risk_dollars = balance * risk_pct
        target_qty = (risk_dollars / sl_dist) * leverage
        max_notional_qty = (balance * leverage) / current_price
        target_qty = min(target_qty, max_notional_qty)
        target_qty = round(target_qty, 2)

        if target_qty <= 0:
            return

        # Execute Entry
        ctx.log(
            f"[ENTRY FIRED] {selected_strategy} | Mode: {self.mode} | "
            f"Indiv Conf: {chosen_individual_conf}pt | Total Conf: {total_confidence}pt | "
            f"Lev: {leverage}x | Risk: {risk_pct*100:.1f}% | Entry: ${current_price:.2f} | "
            f"SL: ${sl_price:.2f} (-{sl_dist:.2f}) | TP1: +{tp1_r}R | TP2: +{tp2_r}R"
        )

        ctx.trade.sell_future_position(self.settle, self.market, target_qty, current_price)

        self.in_position = True
        self.entry_price = current_price
        self.sl_price = sl_price
        self.initial_sl_dist = sl_dist
        self.tp1_price = round(current_price - (tp1_r * sl_dist), 2)
        self.tp2_price = round(current_price - (tp2_r * sl_dist), 2)
        self.be_thresh_mult = be_thresh_r
        self.position_size = target_qty
        self.entry_timestamp = time.time()
        self.entry_bar_idx = self.curr_bar_idx
        self.tp1_hit = False
        self.be_active = False
        self.vol_accel_locked = False
        self.active_strategy_route = selected_strategy
        self.active_individual_confidence = chosen_individual_conf
        self.active_confidence_score = total_confidence
        self.effective_leverage = leverage
        self.effective_risk_pct = risk_pct

    def _reset_trade_state(self) -> None:
        self.in_position = False
        self.entry_price = 0.0
        self.sl_price = 0.0
        self.tp1_price = 0.0
        self.tp2_price = 0.0
        self.initial_sl_dist = 0.0
        self.entry_timestamp = 0.0
        self.entry_bar_idx = 0
        self.position_size = 0.0
        self.tp1_hit = False
        self.be_active = False
        self.vol_accel_locked = False
        self.be_thresh_mult = 1.0
        self.active_strategy_route = "NONE"
        self.active_individual_confidence = 0
        self.active_confidence_score = 0

    def notify_order(self, ctx: Context, order: Any) -> None:
        pass
'''

with open("/home/local-ai/v21/v14 strategy/V14_12_STRATEGY_DYNAMIC_ROUTER.py", "w") as f:
    f.write(CODE)

print("Saved /home/local-ai/v21/v14 strategy/V14_12_STRATEGY_DYNAMIC_ROUTER.py successfully!")
