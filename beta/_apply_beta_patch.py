"""One-shot patch: converts the copied v14 engine into the BETA long-enabled engine.
Long = bullish macro regime only, ALWAYS 1x (never scales in), never concurrent with shorts."""
import re, sys
P = "/home/local-ai/Desktop/vultr/beta/v14_beta_engine.py"
src = open(P, encoding="utf-8").read()

def rep(old, new, count=1):
    global src
    n = src.count(old)
    if n != count:
        sys.exit(f"PATCH FAIL ({n} matches, expected {count}):\n{old[:200]}")
    src = src.replace(old, new)

# ---------- 1. Version + isolated paths (never collide with live bot) ----------
rep('ENGINE_VERSION = "v14.8.1"', 'ENGINE_VERSION = "v14.8.1-beta"')
rep('STATS_FILE = os.getenv("STATS_FILE", "/root/v14-bot/bot_statistics.json")',
    'STATS_FILE = os.getenv("STATS_FILE", "/root/v14-bot-beta/bot_statistics.json")')
rep('LOG_DIR = os.getenv("LOG_DIR", "/root/v14-bot/logs")', 'LOG_DIR = os.getenv("LOG_DIR", "/root/v14-bot-beta/logs")')
rep('self.sock_path = "/tmp/v14_engine.sock"', 'self.sock_path = "/tmp/v14_beta_engine.sock"')
rep('cmd_file = "/root/v14-bot/cmd_trigger.txt"', 'cmd_file = "/root/v14-bot-beta/cmd_trigger.txt"')
rep('MANUAL_EXIT_PREFIXES = ("SHORTCUT", "MANUAL")',
    'MANUAL_EXIT_PREFIXES = ("SHORTCUT", "MANUAL")\n'
    '# BETA: bullish longs (always 1x, never scale-in, never concurrent with shorts)\n'
    'LONG_ENABLED = os.getenv("LONG_ENABLED", "true").lower() == "true"\n'
    'LONG_STRAT_KEY = "BULL_LONG"')

# ---------- 2. Slot side ----------
rep('    stop_armed_price: float = 0.0   # trigger price of this slot\'s own exchange stop order\n    stop_armed_size: float = 0.0\n',
    '    stop_armed_price: float = 0.0   # trigger price of this slot\'s own exchange stop order\n    stop_armed_size: float = 0.0\n'
    '    side: str = "short"             # BETA: "short" or "long"\n\n'
    '    @property\n    def d(self) -> float:\n        """+1 for short, -1 for long. Profit = (entry - price) * size * d."""\n        return -1.0 if self.side == "long" else 1.0\n\n'
    '    @property\n    def close_side(self) -> str:\n        return "sell" if self.side == "long" else "buy"\n')
rep('        self.stop_armed_price = 0.0\n        self.stop_armed_size = 0.0\n\n\n@dataclass',
    '        self.stop_armed_price = 0.0\n        self.stop_armed_size = 0.0\n        self.side = "short"\n\n\n@dataclass')
rep('                    "stop_armed_size": s.stop_armed_size,\n',
    '                    "stop_armed_size": s.stop_armed_size,\n                    "side": s.side,\n')

# ---------- 3. Long strategy profile (1x locked via reduced flag) ----------
rep('domain="VWAS Spread Compression + OBV Flow")\n',
    'domain="VWAS Spread Compression + OBV Flow"),\n'
    '            # === BETA Long (always 1x) ===\n'
    '            "BULL_LONG": StrategyProfile("BULL_LONG", "Bull Funnel Long (BETA)", tier=3, weight=40, tp1_r=1.5, tp2_r=2.5, be_r=0.8, win_rate=0.0, max_dd=0.0, domain="BETA mirrored bullish funnel, 1x only")\n')
rep('            if strat_k in REDUCED_STRATEGIES:\n                strat_obj.reduced = True\n',
    '            if strat_k in REDUCED_STRATEGIES:\n                strat_obj.reduced = True\n'
    '        # BETA: long is ALWAYS 1x — reduced flag forces stage 1 and blocks scale-in\n'
    '        self.strategy_pool[LONG_STRAT_KEY].reduced = True\n'
    '        self.strategy_pool[LONG_STRAT_KEY].enabled = LONG_ENABLED\n'
    '        self.macro_bull_pass = False\n        self.macro_bull_reasons = []\n'
    '        self.funnel_long_score = 0\n')

# ---------- 4. Startup restore/adopt side-aware ----------
rep('                                slot.scale_stage = int(s_info.get("scale_stage", 2))\n',
    '                                slot.scale_stage = int(s_info.get("scale_stage", 2))\n'
    '                                slot.side = str(s_info.get("side", "long" if side == "long" else "short"))\n')
rep('''                    slot.sl_price = round(entry_price + slot.sl_dist, 2)
                    slot.tp1_price = round(entry_price - (strat.tp1_r * slot.sl_dist), 2)
                    slot.tp2_price = round(entry_price - (strat.tp2_r * slot.sl_dist), 2)
                    slot.scale_stage = 2''',
'''                    if side == "long":
                        strat = self.strategy_pool[LONG_STRAT_KEY]
                        slot.active_strat_key = strat.key
                    slot.side = "long" if side == "long" else "short"
                    dd = slot.d
                    slot.sl_price = round(entry_price + dd * slot.sl_dist, 2)
                    slot.tp1_price = round(entry_price - dd * (strat.tp1_r * slot.sl_dist), 2)
                    slot.tp2_price = round(entry_price - dd * (strat.tp2_r * slot.sl_dist), 2)
                    slot.scale_stage = 1 if slot.side == "long" else 2''')
rep('if s.occupied and s.sl_price > 0 and cur_price >= s.sl_price:',
    'if s.occupied and s.sl_price > 0 and (cur_price - s.sl_price) * s.d >= 0:')

# ---------- 5. Bullish macro gate (mirror of bearish gate) ----------
rep('''            self.macro_pass = len(self.macro_hold_reasons) == 0
        except Exception as e:''',
'''            self.macro_pass = len(self.macro_hold_reasons) == 0

            # --- BETA: BULLISH REGIME GATE (mirror of bearish gate) ---
            bull = []
            if not (df_1d["close"].iloc[-1] >= ema20_1d.iloc[-1] * 0.985 and ema20_slope_1d >= -0.05):
                bull.append("1D Not Bullish")
            if not (ema20_4h.iloc[-1] >= ema50_4h.iloc[-1] * 0.985 and ema20_slope_4h >= -0.02):
                bull.append("4H Not Bullish")
            if not (df_1h["close"].iloc[-1] >= ema20_1h.iloc[-1] * 0.985 and ema20_1h.iloc[-1] >= ema50_1h.iloc[-1] * 0.985):
                bull.append("1H Not Bullish")
            if self.rolling_vwap_24h > 0 and self.current_price < (self.rolling_vwap_24h * 0.998):
                bull.append("Price < 24H VWAP")
            if rsi_val > 68.0:
                bull.append(f"1H RSI Overbought ({rsi_val:.1f})")
            if adx_val < 18.0:
                bull.append(f"ADX Low ({adx_val:.1f})")
            if self.macro_atr_1h < 0.20:
                bull.append("ATR Compressed")
            if not atr_breaker_ok:
                bull.append("1D ATR Breaker")
            self.macro_bull_reasons = bull
            self.macro_bull_pass = LONG_ENABLED and len(bull) == 0 and not self.macro_pass
        except Exception as e:''')
rep('''            logger.error(f"Error evaluating macro gates: {e}")
            self.macro_pass = False''',
'''            logger.error(f"Error evaluating macro gates: {e}")
            self.macro_pass = False
            self.macro_bull_pass = False''')

# ---------- 6. Long dispatch (mirrored funnel) before short dispatch ----------
rep('''        # --- DISPATCH TO SOVEREIGN SLOTS ---
        if not self.macro_pass:
            return
''',
'''        # --- BETA: LONG FUNNEL (mirror of short funnel) ---
        lower_wick = min(bar_open, bar_close) - bar_low
        lookback_low = float(df_1m["low"].iloc[-62:-2].min())
        is_bull_reject = bool((lower_wick >= bar_body * 1.05) and (bar_close > bar_open))
        is_bull_engulf = bool((bar_close > bar_open) and ((bar_body / (bar_range + 1e-9)) > 0.55) and (bar_close > prev_close))
        l_candle = bool(is_bull_reject or is_bull_engulf)
        l_sweep = bool(bar_low <= (lookback_low * 1.008) or bar_close <= (lookback_low * 1.010))
        l_volume = bool(self.funnel_volume_ok)
        l_flow = bool(bb_pct_b.iloc[-2] >= 0.05 and cmf_15m.iloc[-2] >= -0.08)
        self.funnel_long_score = int(sum([l_candle, l_sweep, l_volume, l_flow]))
        long_strat = self.strategy_pool[LONG_STRAT_KEY]
        long_strat.proximity_pct = float(self.funnel_long_score * 25.0) if self.macro_bull_pass else -100.0

        if self.macro_bull_pass:
            any_short_open = any(s.occupied and s.side == "short" for s in self.slots.values())
            now_l = time.time()
            last_entry_l = max([s.entry_time for s in self.slots.values() if s.occupied] or [0.0])
            if (self.funnel_long_score >= 2 and not any_short_open and not long_strat.in_position
                    and long_strat.enabled and not long_strat.is_paused
                    and (now_l - long_strat.last_exit_time) >= 900 and (now_l - last_entry_l) >= 10.0):
                free = [s for s in self.slots.values() if not s.occupied]
                if free:
                    free.sort(key=lambda s: -s.tier)  # prefer smallest-budget (T3) slot for beta longs
                    tgt = free[0]
                    recent_low = float(df_1m["low"].iloc[-15:].min())
                    anchor_low = min(lookback_low, bar_low, recent_low)
                    dash_logger.info(f"🐂 [BETA LONG DISPATCH {self.funnel_long_score}/4] Leasing [SLOT-{tgt.slot_no:02d}] to [{LONG_STRAT_KEY}] @ 1x")
                    asyncio.create_task(self.allocate_and_enter_long(tgt.slot_no, current_price, anchor_low))
            return  # bullish regime: never open shorts

        # --- DISPATCH TO SOVEREIGN SLOTS ---
        if not self.macro_pass:
            return
''')

# ---------- 7. Shorts blocked while any long is open ----------
rep('''        if slot.occupied or strat.in_position:
            return

        # 1. Strategy Disabled / Pause Check''',
'''        if slot.occupied or strat.in_position:
            return
        if strat_key == LONG_STRAT_KEY:
            return
        if any(s.occupied and s.side == "long" for s in self.slots.values()):
            dash_logger.info(f"🐂 [{strat_key}] Short blocked: BETA long position open (no hedged netting).")
            return

        # 1. Strategy Disabled / Pause Check''')

# ---------- 8. allocate_and_enter_long ----------
rep('''    async def handle_socket_client(self, reader''',
'''    async def allocate_and_enter_long(self, slot_no: int, current_price: float, lookback_low: float):
        """BETA: open a LONG in this slot. Always 1x notional (= slot budget), never scales in."""
        slot = self.slots[slot_no]
        strat = self.strategy_pool[LONG_STRAT_KEY]
        now = time.time()
        if slot.occupied or strat.in_position or not strat.enabled or strat.is_paused:
            return
        if any(s.occupied and s.side == "short" for s in self.slots.values()):
            return

        utc_d = time.strftime("%Y-%m-%d", time.gmtime())
        if self.daily_pnl_date != utc_d:
            self.daily_pnl_date = utc_d
            self.daily_realized_pnl = 0.0
        if self.daily_realized_pnl <= -(self.account_equity * DAILY_LOSS_LIMIT_PCT):
            dash_logger.info(f"🛑 [DAILY LOSS LIMIT] Blocking BETA long.")
            return
        if not self.dry_run and self.free_margin < 2.0:
            return

        min_breathing_room = max(0.60, 1.2 * self.macro_atr_1h)
        raw_sl_dist = max(min_breathing_room, current_price - lookback_low + (0.25 * self.macro_atr_1h))
        safe_sl_dist = round(min(raw_sl_dist, 3.0 * self.macro_atr_1h), 2)
        sl_price = round(current_price - safe_sl_dist, 2)

        cluster_band = STOP_CLUSTER_ATR_FRAC * self.macro_atr_1h
        if len([s for s in self.slots.values() if s.occupied and abs(s.sl_price - sl_price) <= cluster_band]) >= MAX_STOPS_PER_CLUSTER:
            dash_logger.info(f"🛑 [STOP CLUSTER REJECT] BETA long blocked near SL ${sl_price:.2f}.")
            return

        allocated_margin = round(self.account_equity * slot.budget_pct, 2)
        usable_margin = allocated_margin if self.dry_run else min(allocated_margin, max(0.0, self.free_margin - 1.0))
        target_qty = max(0.1, round((usable_margin * 1.0) / (current_price + 1e-9), 1))   # ALWAYS 1x

        max_trade_risk = self.account_equity * MAX_TRADE_RISK_PCT
        if target_qty * safe_sl_dist > max_trade_risk:
            target_qty = max(0.1, round(max_trade_risk / (safe_sl_dist + 1e-9), 1))
        cur_risk = sum(s.size * s.sl_dist for s in self.slots.values() if s.occupied)
        max_comb = self.account_equity * MAX_COMBINED_RISK_PCT
        if cur_risk + target_qty * safe_sl_dist > max_comb:
            target_qty = round((max_comb - cur_risk) / (safe_sl_dist + 1e-9), 1)
            if target_qty < 0.1:
                dash_logger.info("🛑 [PORTFOLIO RISK CAP] BETA long blocked.")
                return

        notional = round(target_qty * current_price, 2)
        dash_logger.info("")
        dash_logger.info("**************************************************************************")
        dash_logger.info(f"🐂 [BETA LONG ENTRY 1x] >>> [SLOT-{slot.slot_no:02d}] -> [{LONG_STRAT_KEY}] <<<")
        dash_logger.info(f"   Size: {target_qty} SOL (${notional:,.2f} Notional, 1x) | Entry: ${current_price:.2f} | SL: ${sl_price:.2f} (-${safe_sl_dist:.2f})")
        dash_logger.info(f"   Targets: TP1 (+{strat.tp1_r}R) ${current_price + strat.tp1_r*safe_sl_dist:.2f} | TP2 (+{strat.tp2_r}R) ${current_price + strat.tp2_r*safe_sl_dist:.2f}")
        dash_logger.info("**************************************************************************")

        order_id = f"paper-long-{int(now)}"
        if not self.dry_run:
            try:
                order = await self.exchange.create_order(self.market, "market", "buy", target_qty, params={"reduceOnly": False})
                order_id = order.get("id")
            except Exception as e:
                logger.error(f"Error executing BETA long entry [SLOT-{slot.slot_no:02d}]: {e}")
                return

        slot.occupied = True
        slot.side = "long"
        slot.active_strat_key = LONG_STRAT_KEY
        slot.entry_price = current_price
        slot.sl_price = sl_price
        slot.sl_dist = safe_sl_dist
        slot.tp1_price = round(current_price + strat.tp1_r * safe_sl_dist, 2)
        slot.tp2_price = round(current_price + strat.tp2_r * safe_sl_dist, 2)
        slot.size = target_qty
        slot.entry_time = now
        slot.tp1_hit = False
        slot.be_active = False
        slot.scale_stage = 1
        slot.order_id = order_id
        strat.current_slot_no = slot.slot_no
        await self.arm_slot_exchange_stop(slot)
        self.save_statistics()

    async def handle_socket_client(self, reader''')

# ---------- 9. Exits: side-aware ----------
rep('''        latest_entry_time = max(s.entry_time for s in occupied_slots)
        if (cur_time - latest_entry_time >= 30.0) and (self.master_stop_price > 0 and tick_price >= self.master_stop_price):
            dash_logger.info(f"🛑 [MASTER STOP LOSS TRIGGERED] Tick ${tick_price:.2f} breached Master SL ${self.master_stop_price:.2f}!")
            for s in list(occupied_slots):''',
'''        latest_entry_time = max(s.entry_time for s in occupied_slots)
        short_slots = [s for s in occupied_slots if s.side == "short"]
        if short_slots and (cur_time - latest_entry_time >= 30.0) and (self.master_stop_price > 0 and tick_price >= self.master_stop_price):
            dash_logger.info(f"🛑 [MASTER STOP LOSS TRIGGERED] Tick ${tick_price:.2f} breached Master SL ${self.master_stop_price:.2f}!")
            for s in list(short_slots):''')
rep('''            if not s.be_active and tick_price <= (s.entry_price - (strat.be_r * s.sl_dist)):
                s.sl_price = min(s.sl_price, s.entry_price)''',
'''            d = s.d
            if not s.be_active and (s.entry_price - tick_price) * d >= (strat.be_r * s.sl_dist):
                s.sl_price = min(s.sl_price, s.entry_price) if d > 0 else max(s.sl_price, s.entry_price)''')
rep('            if tick_price >= s.sl_price:\n                dash_logger.info(f"🛑 [SLOT-{s.slot_no:02d} | {strat.key}] STOP LOSS HIT: Price ${tick_price:.2f} >= SL',
    '            if (tick_price - s.sl_price) * d >= 0:\n                dash_logger.info(f"🛑 [SLOT-{s.slot_no:02d} | {strat.key}] STOP LOSS HIT: Price ${tick_price:.2f} vs SL')
rep('            if not s.tp1_hit and tick_price <= s.tp1_price:', '            if not s.tp1_hit and (s.tp1_price - tick_price) * d >= 0:')
rep('                partial_realized_usd = (s.entry_price - tick_price) * scale_qty',
    '                partial_realized_usd = (s.entry_price - tick_price) * scale_qty * d')
rep('await self.exchange.create_order(self.market, "market", "buy", scale_qty, params={"reduceOnly": True})',
    'await self.exchange.create_order(self.market, "market", s.close_side, scale_qty, params={"reduceOnly": True})')
rep('                s.sl_price = round(s.entry_price - 0.75 * s.sl_dist, 2)',
    '                s.sl_price = round(s.entry_price - d * 0.75 * s.sl_dist, 2)')
rep('            elif tick_price <= s.tp2_price:', '            elif (s.tp2_price - tick_price) * d >= 0:')
rep('(elapsed_mins >= 90.0 and tick_price >= s.entry_price + (0.30 * s.sl_dist))',
    '(elapsed_mins >= 90.0 and (tick_price - s.entry_price) * d >= (0.30 * s.sl_dist))')

# ---------- 10. close_slot / exchange stop / master SL ----------
rep('        realized_usd = (slot.entry_price - self.current_price) * exec_qty',
    '        realized_usd = (slot.entry_price - self.current_price) * exec_qty * slot.d')
rep('await self.exchange.create_order(self.market, "market", "buy", exec_qty, params={"reduceOnly": True})',
    'await self.exchange.create_order(self.market, "market", slot.close_side, exec_qty, params={"reduceOnly": True})')
rep('''                self.market,
                "market",
                "buy",
                target_qty,
                params={"stopLossPrice": target_sl, "reduceOnly": True}''',
'''                self.market,
                "market",
                slot.close_side,
                target_qty,
                params={"stopLossPrice": target_sl, "reduceOnly": True}''')
rep('''        occupied_slots = [s for s in self.slots.values() if s.occupied and s.size > 0]
        if len(occupied_slots) == 0:
            if self.master_stop_order_id and not self.dry_run:''',
'''        # BETA: master ceiling only protects shorts; longs rely on their per-slot exchange stop
        occupied_slots = [s for s in self.slots.values() if s.occupied and s.size > 0 and s.side == "short"]
        if len(occupied_slots) == 0:
            if self.master_stop_order_id and not self.dry_run:''')
rep('''                        if live_contracts > 0:
                            dash_logger.info(f"🧹 [BROKER FLATTEN] Market closing {live_contracts} residual contracts on Gate.io...")
                            await self.exchange.create_order(self.market, "market", "buy", round(live_contracts, 1), params={"reduceOnly": True})''',
'''                        if live_contracts > 0:
                            flat_side = "sell" if p.get("side") == "long" else "buy"
                            dash_logger.info(f"🧹 [BROKER FLATTEN] Market closing {live_contracts} residual {p.get('side')} contracts on Gate.io...")
                            await self.exchange.create_order(self.market, "market", flat_side, round(live_contracts, 1), params={"reduceOnly": True})''')

# ---------- 11. Dashboard ----------
rep('''        upnl_usd = (avg_entry_price - self.current_price) * total_sol_contracts if total_sol_contracts > 0 else 0.0''',
'''        upnl_usd = sum((s.entry_price - self.current_price) * s.size * s.d for s in occupied_slots)''')
rep('''                unrealized = (s.entry_price - self.current_price) * s.size
''', '''                unrealized = (s.entry_price - self.current_price) * s.size * s.d
''')
rep('''                pnl_pct = ((s.entry_price - self.current_price) / s.entry_price) * self.base_leverage * 100.0
                r_mult = (s.entry_price - self.current_price) / (s.sl_dist + 1e-9)''',
'''                pnl_pct = ((s.entry_price - self.current_price) * s.d / s.entry_price) * self.base_leverage * 100.0
                r_mult = (s.entry_price - self.current_price) * s.d / (s.sl_dist + 1e-9)''')
rep('''                stage_str = f"{C_CYAN}1x PROBE{C_RESET}" if s.scale_stage == 1''',
'''                stage_str = f"{C_GREEN}🐂 LONG 1x{C_RESET}" if s.side == "long" else f"{C_CYAN}1x PROBE{C_RESET}" if s.scale_stage == 1''')
rep('''        dash_logger.info(f"Macro Gate Status: {macro_status_str}")''',
'''        dash_logger.info(f"Macro Gate Status: {macro_status_str}")
        if self.macro_bull_pass:
            dash_logger.info(f"🐂 BETA Long Gate: {C_GREEN}OPEN (1x only){C_RESET} | Long Funnel: {self.funnel_long_score}/4")
        else:
            dash_logger.info(f"🐂 BETA Long Gate: {C_GRAY}CLOSED: {', '.join(self.macro_bull_reasons[:3]) or ('Bearish regime' if self.macro_pass else 'n/a')}{C_RESET}")''')

open(P, "w", encoding="utf-8").write(src)
print("BETA PATCH APPLIED OK")
