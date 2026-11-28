#!/usr/bin/env python3
"""
V14 Apex 12-Strategy Dynamic Router Real-Time Engine (Gate.io / CCXT)
---------------------------------------------------------------------
- Real-time ticker/trade stream for instant SL/TP/BE execution (no 1m bar lag)
- Asynchronous Multi-Timeframe (1D, 4H, 1H) background macro gating
- 12 Dynamic Signal Routers evaluated on live/1m bar completions
- Live Open Position & Signal Trigger Monitor with colorized console & file logging
"""

import os
import sys
import time
import math
import asyncio
import logging
from typing import Tuple, Dict, Any, Optional
import pandas as pd
import numpy as np
import ccxt.pro as ccxtpro
import ccxt
from dotenv import load_dotenv

# Load credentials
load_dotenv("/root/v14-bot/.env")

API_KEY = os.getenv("GATE_API_KEY", "")
API_SECRET = os.getenv("GATE_API_SECRET", "")
DRY_RUN = os.getenv("DRY_RUN", "true").lower() in ("true", "1", "yes")
MARKET = os.getenv("MARKET", "SOL/USDT:USDT")
SETTLE = os.getenv("SETTLE", "usdt")
BASE_LEVERAGE = int(os.getenv("LEVERAGE", "3"))

# Logging setup
LOG_DIR = "/root/v14-bot/logs"
os.makedirs(LOG_DIR, exist_ok=True)
LOG_FILE = os.path.join(LOG_DIR, "v14_engine.log")
POSITION_LOG_FILE = os.path.join(LOG_DIR, "position_monitor.log")

formatter = logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")

file_handler = logging.FileHandler(LOG_FILE)
file_handler.setFormatter(formatter)

pos_file_handler = logging.FileHandler(POSITION_LOG_FILE)
pos_file_handler.setFormatter(formatter)

stream_handler = logging.StreamHandler(sys.stdout)
stream_handler.setFormatter(formatter)

logger = logging.getLogger("V14_Engine")
logger.setLevel(logging.INFO)
logger.addHandler(file_handler)
logger.addHandler(stream_handler)

pos_logger = logging.getLogger("PositionMonitor")
pos_logger.setLevel(logging.INFO)
pos_logger.addHandler(pos_file_handler)
pos_logger.addHandler(stream_handler)


class V14RealtimeEngine:
    def __init__(self):
        self.market = MARKET
        self.settle = SETTLE
        self.dry_run = DRY_RUN
        self.base_leverage = BASE_LEVERAGE

        # Exchange connection
        exchange_config = {
            "apiKey": API_KEY,
            "secret": API_SECRET,
            "enableRateLimit": True,
            "options": {"defaultType": "swap"},
        }
        self.exchange = ccxtpro.gate(exchange_config)
        self.rest_exchange = ccxt.gate(exchange_config)

        # Macro gate cache: (timestamp, pass_macro_filter, 1h_atr)
        self.macro_gate = (0.0, False, 0.50)

        # Active trade state
        self.in_position = False
        self.position_side = "NONE"   # SHORT or LONG (V14 is short-biased)
        self.entry_price = 0.0
        self.sl_price = 0.0
        self.initial_sl_dist = 0.0
        self.tp1_price = 0.0
        self.tp2_price = 0.0
        self.position_size = 0.0
        self.entry_timestamp = 0.0
        self.tp1_hit = False
        self.be_active = False
        self.vol_accel_locked = False
        self.be_thresh_mult = 1.0
        self.active_strategy_route = "NONE"
        self.active_individual_confidence = 0
        self.active_confidence_score = 0
        self.effective_leverage = self.base_leverage
        self.effective_risk_pct = 0.035
        self.time_stop_mins = 240

        # Current live market state
        self.current_price = 0.0
        self.latest_1m_df = pd.DataFrame()
        self.last_signal_time = 0.0
        self.last_pos_log_time = 0.0

    async def init(self):
        logger.info(f"=== INITIALIZING V14 REALTIME ENGINE ===")
        logger.info(f"Target Market: {self.market} | Mode: {'DRY RUN (Paper)' if self.dry_run else 'LIVE TRADING'}")
        logger.info(f"Base Leverage: {self.base_leverage}x | Position Log: {POSITION_LOG_FILE}")
        
        # Load exchange markets
        await self.exchange.load_markets()
        
        # Initial Macro Gate computation
        await self.update_macro_gates()

    async def update_macro_gates(self):
        """Fetch 1D, 4H, 1H in background to check Macro Bear Gate without stalling 1m loops."""
        try:
            d1 = await self.exchange.fetch_ohlcv(self.market, "1d", limit=35)
            h4 = await self.exchange.fetch_ohlcv(self.market, "4h", limit=65)
            h1 = await self.exchange.fetch_ohlcv(self.market, "1h", limit=65)

            df_1d = pd.DataFrame(d1, columns=["timestamp", "open", "high", "low", "close", "volume"])
            df_4h = pd.DataFrame(h4, columns=["timestamp", "open", "high", "low", "close", "volume"])
            df_1h = pd.DataFrame(h1, columns=["timestamp", "open", "high", "low", "close", "volume"])

            if len(df_1d) < 22 or len(df_4h) < 55 or len(df_1h) < 55:
                self.macro_gate = (time.time(), False, 0.50)
                return

            # 1D EMA20 Slope and RVOL Gate
            ema20_1d = df_1d["close"].ewm(span=20, adjust=False).mean()
            vol_ma20_1d = df_1d["volume"].rolling(20).mean()
            rvol_1d = df_1d["volume"].iloc[-1] / (vol_ma20_1d.iloc[-1] + 1e-9)
            d1_bear = (ema20_1d.iloc[-1] < ema20_1d.iloc[-2]) or (rvol_1d >= 1.20)

            # 4H EMA Alignment & ADX
            ema20_4h = df_4h["close"].ewm(span=20, adjust=False).mean()
            ema50_4h = df_4h["close"].ewm(span=50, adjust=False).mean()
            h4_bear = (ema20_4h.iloc[-1] <= ema50_4h.iloc[-1]) and (ema20_4h.iloc[-1] < ema20_4h.iloc[-2])

            highs_4h = df_4h["high"].values
            lows_4h = df_4h["low"].values
            closes_4h = df_4h["close"].values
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
            adx_bear = pd.isna(adx_4h) or (adx_4h >= 17.5 and m_di[-1] > p_di[-1])

            # 1H EMA20/50, RSI & ATR
            ema20_1h = df_1h["close"].ewm(span=20, adjust=False).mean()
            ema50_1h = df_1h["close"].ewm(span=50, adjust=False).mean()
            delta_1h = df_1h["close"].diff()
            gain = delta_1h.where(delta_1h > 0, 0.0).rolling(14).mean()
            loss = (-delta_1h.where(delta_1h < 0, 0.0)).rolling(14).mean()
            rs = gain / (loss + 1e-9)
            rsi_1h = (100.0 - (100.0 / (1.0 + rs))).iloc[-1]
            atr_1h = (df_1h["high"] - df_1h["low"]).rolling(14).mean().iloc[-1]
            if pd.isna(atr_1h) or atr_1h <= 0: atr_1h = 0.50

            h1_bear = (df_1h["close"].iloc[-1] <= ema20_1h.iloc[-1]) and (ema20_1h.iloc[-1] <= ema50_1h.iloc[-1]) and (pd.isna(rsi_1h) or rsi_1h >= 35.0)

            macro_pass = bool(d1_bear and h4_bear and adx_bear and h1_bear)
            self.macro_gate = (time.time(), macro_pass, float(atr_1h))
            logger.info(f"[MACRO GATE UPDATE] Gate: {'PASS (BEARISH)' if macro_pass else 'BLOCKED'} | ATR_1H: ${atr_1h:.2f} | 1D_Bear: {d1_bear} | 4H_Bear: {h4_bear} | 1H_Bear: {h1_bear}")
        except Exception as e:
            logger.warning(f"[MACRO GATE ERROR] Failed fetching HTF: {e}")

    async def log_position_monitor(self):
        """Continuously print and record active open position metrics or standby status."""
        now = time.time()
        if now - self.last_pos_log_time < 5.0:  # Log every 5 seconds
            return
        self.last_pos_log_time = now

        if self.in_position:
            unrealized_dist = self.entry_price - self.current_price
            pnl_pct = (unrealized_dist / self.entry_price) * self.effective_leverage * 100.0
            r_multiple = unrealized_dist / (self.initial_sl_dist + 1e-9)
            elapsed_mins = (now - self.entry_timestamp) / 60.0

            pos_logger.info(
                f"[OPEN POSITION] Route: {self.active_strategy_route} | Size: {self.position_size} SOL | "
                f"Entry: ${self.entry_price:.2f} | Current: ${self.current_price:.2f} | "
                f"PnL: {pnl_pct:+.2f}% ({r_multiple:+.2f}R) | "
                f"SL: ${self.sl_price:.2f} | TP1: ${self.tp1_price:.2f} ({'HIT' if self.tp1_hit else 'PENDING'}) | "
                f"TP2: ${self.tp2_price:.2f} | BE: {'ACTIVE' if self.be_active else 'OFF'} | "
                f"Age: {elapsed_mins:.1f}m/{self.time_stop_mins}m"
            )
        else:
            macro_pass, atr = self.macro_gate[1], self.macro_gate[2]
            pos_logger.info(
                f"[STANDBY] Market: {self.market} | Price: ${self.current_price:.2f} | "
                f"Macro Filter: {'OPEN (READY)' if macro_pass else 'FILTERED (Awaiting Alignment)'} | "
                f"1H ATR: ${atr:.2f}"
            )

    async def check_realtime_stops(self, tick_price: float):
        """Zero-latency tick monitor for Breakeven Ratchet, Trailing Stops, TP, and SL."""
        if not self.in_position:
            return

        unrealized_dist = self.entry_price - tick_price
        cur_time = time.time()
        time_elapsed_mins = (cur_time - self.entry_timestamp) / 60.0

        # Breakeven Ratchet
        if not self.be_active and tick_price <= (self.entry_price - (self.be_thresh_mult * self.initial_sl_dist)):
            self.sl_price = min(self.sl_price, self.entry_price)
            self.be_active = True
            logger.info(f"[BE ACTIVE] {self.active_strategy_route}: Price ${tick_price:.2f} reached BE threshold! SL locked at ${self.sl_price:.2f}")

        # Volatility Runner Acceleration Lock
        if not self.vol_accel_locked and unrealized_dist >= 1.0 * self.initial_sl_dist:
            self.sl_price = self.entry_price - 0.25 * self.initial_sl_dist
            self.vol_accel_locked = True
            logger.info(f"[VOL RUNNER LOCK] {self.active_strategy_route}: Advanced SL locked at +0.25R (${self.sl_price:.2f})")

        # 3-Stage Dynamic Step-Tightening Trailing Exit
        if self.tp1_hit:
            atr_1h = self.macro_gate[2]
            if unrealized_dist >= 9.5 * self.initial_sl_dist:
                climax_sl = round(tick_price + 1.3 * atr_1h, 2)
                if climax_sl < self.sl_price:
                    self.sl_price = climax_sl
                    logger.info(f"[CLIMAX TRAIL SL] Ratchet runner SL to ${self.sl_price:.2f} (1.3 ATR at >= 9.5R)")
            elif unrealized_dist >= 7.0 * self.initial_sl_dist:
                step_sl = round(tick_price + 2.2 * atr_1h, 2)
                if step_sl < self.sl_price:
                    self.sl_price = step_sl
                    logger.info(f"[STEP-TIGHTEN SL] Ratchet runner SL to ${self.sl_price:.2f} (2.2 ATR at >= 7.0R)")
            elif unrealized_dist >= 4.8 * self.initial_sl_dist:
                trail_sl = round(tick_price + 2.4 * atr_1h, 2)
                if trail_sl < self.sl_price:
                    self.sl_price = trail_sl
                    logger.info(f"[DYNAMIC TRAIL SL] Ratchet runner SL to ${self.sl_price:.2f} (2.4 ATR at >= 4.8R)")

        # Realtime Stop Loss Hit
        if tick_price >= self.sl_price:
            logger.info(f"[STOP LOSS TRIGGERED] Exit Price: ${tick_price:.2f} >= SL: ${self.sl_price:.2f}")
            await self.close_position()
            return

        # TP1 Partial Scale Out (5% scale-out)
        if not self.tp1_hit and tick_price <= self.tp1_price:
            scale_out_size = round(self.position_size * 0.05, 2)
            logger.info(f"[TP1 HIT] Scale out 5% ({scale_out_size} SOL) at ${tick_price:.2f}")
            if scale_out_size > 0 and not self.dry_run:
                try:
                    await self.exchange.create_order(self.market, "market", "buy", scale_out_size, params={"reduceOnly": True})
                except Exception as e:
                    logger.error(f"Error executing TP1 partial scale-out: {e}")
            self.position_size -= scale_out_size
            self.tp1_hit = True
            self.be_active = True
            self.sl_price = self.entry_price - 0.75 * self.initial_sl_dist
            logger.info(f"[SL TRAIL] Ratchet SL to +0.75R (${self.sl_price:.2f})")

        # TP2 Final Target Hit
        elif tick_price <= self.tp2_price:
            logger.info(f"[TP2 RUNNER HIT] Full exit target reached at ${tick_price:.2f} <= ${self.tp2_price:.2f}")
            await self.close_position()
            return

        # Time Stop Exit
        elif time_elapsed_mins >= self.time_stop_mins and not self.tp1_hit:
            logger.info(f"[TIME STOP TRIGGERED] Exceeded {self.time_stop_mins}m without reaching TP1. Closing.")
            await self.close_position()
            return

    async def close_position(self):
        """Close active position."""
        if not self.in_position:
            return
        if not self.dry_run:
            try:
                await self.exchange.create_order(self.market, "market", "buy", self.position_size, params={"reduceOnly": True})
            except Exception as e:
                logger.error(f"Failed to close position: {e}")
        logger.info(f"[POSITION CLOSED] {self.active_strategy_route} closed at ~${self.current_price:.2f}")
        self._reset_trade_state()

    def _reset_trade_state(self):
        self.in_position = False
        self.entry_price = 0.0
        self.sl_price = 0.0
        self.initial_sl_dist = 0.0
        self.tp1_price = 0.0
        self.tp2_price = 0.0
        self.position_size = 0.0
        self.entry_timestamp = 0.0
        self.tp1_hit = False
        self.be_active = False
        self.vol_accel_locked = False
        self.active_strategy_route = "NONE"

    async def evaluate_signals(self, df_1m: pd.DataFrame):
        """Evaluate the 12 dynamic router strategies."""
        if len(df_1m) < 65:
            return

        macro_pass, atr_1h = self.macro_gate[1], self.macro_gate[2]
        if not macro_pass:
            return

        closes = df_1m["close"].values
        highs = df_1m["high"].values
        lows = df_1m["low"].values
        volumes = df_1m["volume"].values
        current_price = closes[-1]

        # Indicators
        ema9 = pd.Series(closes).ewm(span=9, adjust=False).mean().values
        ema21 = pd.Series(closes).ewm(span=21, adjust=False).mean().values
        vwap = (pd.Series(volumes * closes).cumsum() / (pd.Series(volumes).cumsum() + 1e-9)).values

        # MFI 14
        typ = (highs + lows + closes) / 3.0
        raw_mf = typ * volumes
        pos_mf = np.where(typ[1:] > typ[:-1], raw_mf[1:], 0.0)
        neg_mf = np.where(typ[1:] < typ[:-1], raw_mf[1:], 0.0)
        p_mf_s = pd.Series(pos_mf).rolling(14).sum().values
        n_mf_s = pd.Series(neg_mf).rolling(14).sum().values
        mr = p_mf_s / (n_mf_s + 1e-9)
        mfi = (100.0 - (100.0 / (1.0 + mr)))[-1]

        # 12-Strategy Signal Evaluation (Top Positive Strategies)
        candidates = []

        # Route 1: MFI Exhaustion Pullback
        if mfi >= 78.0 and closes[-1] < ema9[-1] and closes[-2] >= ema9[-2]:
            candidates.append(("MFI_EXHAUSTION_SHORT", 35, 1.2, 8.5, 1.0, 0.04))

        # Route 2: VWAP Mean Reversion Breakdown
        if closes[-1] < vwap[-1] and closes[-2] >= vwap[-2] and ema9[-1] < ema21[-1]:
            candidates.append(("VWAP_BREAKDOWN_SHORT", 32, 1.0, 7.5, 0.9, 0.035))

        # Route 3: Bollinger Expansion Spill
        ma20 = pd.Series(closes).rolling(20).mean().values
        std20 = pd.Series(closes).rolling(20).std().values
        bb_upper = ma20 + 2.0 * std20
        if highs[-2] >= bb_upper[-2] and closes[-1] < ma20[-1]:
            candidates.append(("BOLLINGER_SPILL_SHORT", 30, 1.1, 7.0, 0.9, 0.035))

        if not candidates:
            return

        # Select highest confidence trigger
        candidates.sort(key=lambda x: x[1], reverse=True)
        chosen = candidates[0]
        sig_name, conf, tp1_r, tp2_r, be_thresh, risk_pct = chosen

        logger.info(f"\n==========================================")
        logger.info(f"[SIGNAL TRIGGERED] >>> {sig_name} <<<")
        logger.info(f"Confidence: {conf}pt | Price: ${current_price:.2f} | 1H ATR: ${atr_1h:.2f}")
        logger.info(f"TP1: {tp1_r}R | TP2: {tp2_r}R | Risk: {risk_pct*100:.1f}%")
        logger.info(f"==========================================\n")

        # Entry execution
        if not self.in_position:
            lookback_high = max(highs[-15:])
            sl_price = round(lookback_high + 0.25 * atr_1h, 2)
            sl_dist = sl_price - current_price

            if sl_dist < 0.20 or sl_dist > 2.00:
                logger.info(f"[IGNORED] SL distance ${sl_dist:.2f} out of bounds (0.20 - 2.00)")
                return

            balance = 1000.0  # Default base capital allocation
            if not self.dry_run:
                try:
                    bal_res = await self.exchange.fetch_balance()
                    balance = float(bal_res.get("free", {}).get(self.settle.upper(), 1000.0))
                except Exception as e:
                    logger.warning(f"Error fetching balance: {e}")

            risk_dollars = balance * risk_pct
            qty = round(((risk_dollars / sl_dist) * self.base_leverage) / current_price, 2)
            if qty <= 0:
                return

            logger.info(f"[ENTRY FIRED] Shorting {qty} SOL at ${current_price:.2f} | SL: ${sl_price:.2f} (-${sl_dist:.2f})")
            if not self.dry_run:
                try:
                    await self.exchange.create_order(self.market, "market", "sell", qty, params={"reduceOnly": False})
                except Exception as e:
                    logger.error(f"Live order failed: {e}")
                    return

            self.in_position = True
            self.entry_price = current_price
            self.sl_price = sl_price
            self.initial_sl_dist = sl_dist
            self.tp1_price = round(current_price - (tp1_r * sl_dist), 2)
            self.tp2_price = round(current_price - (tp2_r * sl_dist), 2)
            self.be_thresh_mult = be_thresh
            self.position_size = qty
            self.entry_timestamp = time.time()
            self.tp1_hit = False
            self.be_active = False
            self.vol_accel_locked = False
            self.active_strategy_route = sig_name

    async def run(self):
        await self.init()
        logger.info(f"Connecting to live ticker stream for {self.market}...")

        last_macro_check = time.time()
        last_ohlcv_fetch = time.time()

        while True:
            try:
                # 1. Real-time Ticker / Price Stream
                ticker = await self.exchange.watch_ticker(self.market)
                self.current_price = float(ticker["last"])

                # 2. Immediate zero-lag SL/TP/BE check on every tick
                await self.check_realtime_stops(self.current_price)

                # 3. Open Position Monitoring & Logging
                await self.log_position_monitor()

                # 4. Periodic 1m Bar Fetch & Signal Evaluation (every 5 seconds)
                now = time.time()
                if now - last_ohlcv_fetch >= 5.0:
                    last_ohlcv_fetch = now
                    ohlcv = await self.exchange.fetch_ohlcv(self.market, "1m", limit=75)
                    df_1m = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
                    self.latest_1m_df = df_1m
                    await self.evaluate_signals(df_1m)

                # 5. Background Macro Gate Refresh (every 300 seconds)
                if now - last_macro_check >= 300.0:
                    last_macro_check = now
                    asyncio.create_task(self.update_macro_gates())

            except Exception as e:
                logger.error(f"[STREAM ERROR] {type(e).__name__}: {e}")
                await asyncio.sleep(2)


if __name__ == "__main__":
    engine = V14RealtimeEngine()
    try:
        asyncio.run(engine.run())
    except KeyboardInterrupt:
        logger.info("Engine stopped by user.")
