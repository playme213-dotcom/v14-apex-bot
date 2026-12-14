import re

with open('live/slot_engine.py', 'r') as f:
    content = f.read()

funnel_method = '''
    @staticmethod
    def _sub_market_funnel_confirm(
            frames: dict[str, pd.DataFrame], signal: dict,
            cfg: dict | None = None) -> dict:
        """Four-part confirmation gate for sub-market SHORT entries.

        Mirrors the MAIN market 4/4 funnel.  Entry fires on a fresh transition:
        the funnel must come from below 4/4 and hit 4/4 on this bar.  This
        prevents entering on a stale setup that has been 4/4 for several bars.

        Criteria:
          1. Candle     - 1m rejection candle: bearish close, upper wick >=
                          25% of range, close in lower half of range.
          2. Sweep      - Price broke the prior 1m low (structure confirmation).
          3. Volume     - Entry 1m volume above the 20-candle average.
          4. Trend      - 5m tape not bullish and 5m RSI not rising.

        Returns:
          dict with "ok" (bool), "reason" (str), "meta" (dict with
          funnel_score, individual flags, and fresh_44 transition flag).
        """
        cfg = cfg or {}
        enabled = str(cfg.get("sub_market_funnel_enabled", "1")).strip().lower() in (
            "1", "true", "yes", "on")
        if not enabled:
            return {"ok": True, "reason": "sub-market funnel off",
                    "meta": {"funnel_score": 4, "funnel_min_score": 0,
                             "fresh_44": True}}

        df_1m = frames.get("1m") if isinstance(frames, dict) else None
        df_5m = frames.get("5m") if isinstance(frames, dict) else None
        if df_1m is None or len(df_1m) < 25:
            return {"ok": False, "reason": "1m funnel data missing", "meta": {}}

        d1 = df_1m.iloc[:-1].copy()
        if len(d1) < 20:
            return {"ok": False, "reason": "1m funnel warmup", "meta": {}}

        o1 = d1["open"].astype(float)
        h1 = d1["high"].astype(float)
        l1 = d1["low"].astype(float)
        c1 = d1["close"].astype(float)
        v1 = d1["volume"].astype(float)

        last_open = float(o1.iloc[-1])
        last_high = float(h1.iloc[-1])
        last_low = float(l1.iloc[-1])
        last_close = float(c1.iloc[-1])
        prev_close = float(c1.iloc[-2])
        prev_low = float(l1.iloc[-2])

        bar_range = max(last_high - last_low, 1e-12)
        bearish = last_close < last_open
        upper_wick = last_high - max(last_open, last_close)
        lower_half = last_close <= last_low + bar_range * 0.60

        rejection = upper_wick >= bar_range * 0.25
        engulfing = bearish and last_open >= prev_close and last_close <= prev_close
        funnel_candle_ok = bool(bearish and lower_half and (rejection or engulfing))

        funnel_sweep_ok = bool(last_close < prev_low)

        vol_avg = float(v1.rolling(20, min_periods=5).mean().iloc[-1])
        vol_mult = float(cfg.get("sub_market_funnel_volume_mult", "1.0") or 1.0)
        funnel_volume_ok = bool(float(v1.iloc[-1]) > vol_avg * vol_mult)

        funnel_trend_ok = True
        trend_reason = "5m n/a"
        if df_5m is not None and len(df_5m) >= 25:
            d5 = df_5m.iloc[:-1].copy()
            if len(d5) >= 20:
                o5 = d5["open"].astype(float)
                c5 = d5["close"].astype(float)
                ema9_5 = c5.ewm(span=9, adjust=False).mean()
                delta5 = c5.diff()
                gain5 = delta5.clip(lower=0.0).rolling(14, min_periods=14).mean()
                loss5 = (-delta5).clip(lower=0.0).rolling(14, min_periods=14).mean()
                rs5 = gain5 / loss5.replace(0.0, np.nan)
                rsi5 = 100.0 - 100.0 / (1.0 + rs5)
                rsi5_now = float(rsi5.iloc[-1]) if pd.notna(rsi5.iloc[-1]) else 50.0
                rsi5_prev = float(rsi5.iloc[-2]) if pd.notna(rsi5.iloc[-2]) else 50.0
                five_bullish = (float(c5.iloc[-1]) > float(o5.iloc[-1])
                                and float(c5.iloc[-1]) > float(ema9_5.iloc[-1]))
                rsi_rising = rsi5_now > rsi5_prev + 0.5
                funnel_trend_ok = bool(not five_bullish and not rsi_rising)
                trend_reason = f"5m bullish={five_bullish} rsi_rising={rsi_rising}"

        flags = {
            "funnel_candle_ok": funnel_candle_ok,
            "funnel_sweep_ok": funnel_sweep_ok,
            "funnel_volume_ok": funnel_volume_ok,
            "funnel_trend_ok": funnel_trend_ok,
        }
        funnel_score = sum(1 for v in flags.values() if v)
        min_score = int(float(cfg.get("sub_market_funnel_min_score", "4") or 4))
        min_score = max(1, min(4, min_score))

        fresh_44 = False
        if funnel_score == 4 and len(d1) >= 21:
            po1 = d1["open"].astype(float).iloc[-2]
            ph1 = d1["high"].astype(float).iloc[-2]
            pl1 = d1["low"].astype(float).iloc[-2]
            pc1 = d1["close"].astype(float).iloc[-2]
            pv1 = d1["volume"].astype(float).iloc[-2]
            pprev_close = float(c1.iloc[-3]) if len(d1) >= 3 else pc1
            pprev_low = float(l1.iloc[-3]) if len(d1) >= 3 else pl1
            pbar_range = max(ph1 - pl1, 1e-12)
            pbearish = pc1 < po1
            pupper_wick = ph1 - max(po1, pc1)
            plower_half = pc1 <= pl1 + pbar_range * 0.60
            prejection = pupper_wick >= pbar_range * 0.25
            pengulfing = pbearish and po1 >= pprev_close and pc1 <= pprev_close
            pcandle_ok = bool(pbearish and plower_half and (prejection or pengulfing))
            psweep_ok = bool(pc1 < pprev_low)
            pvol_avg = float(v1.rolling(20, min_periods=5).mean().iloc[-2])
            pvolume_ok = bool(float(v1.iloc[-2]) > pvol_avg * vol_mult)
            ptrend_ok = funnel_trend_ok
            pscore = sum(1 for v in [pcandle_ok, psweep_ok, pvolume_ok, ptrend_ok] if v)
            fresh_44 = bool(pscore < 4)

        ok = funnel_score >= min_score and (fresh_44 or min_score < 4)
        reason = (f"sub-market funnel {funnel_score}/4 confirmed fresh"
                  if ok else f"sub-market funnel {funnel_score}/4 incomplete")
        meta = {
            "funnel_score": funnel_score,
            "funnel_min_score": min_score,
            "funnel_trend": trend_reason,
            "fresh_44": fresh_44,
        }
        meta.update(flags)
        return {"ok": ok, "reason": reason, "meta": meta}

'''

anchor = '        }\n\n    @staticmethod\n    def _sub_market_indicator_snapshot('
replacement = '        }\n' + funnel_method + '\n    @staticmethod\n    def _sub_market_indicator_snapshot('

if anchor not in content:
    print("ERROR: anchor not found")
    exit(1)

content = content.replace(anchor, replacement, 1)

config_anchor = '            "max_chase_atr": float(\n                os.getenv("SUB_MARKET_MAX_CHASE_ATR", "1.8") or 1.8),\n'
config_addition = config_anchor + '''            "sub_market_funnel_enabled": os.getenv(
                "SUB_MARKET_FUNNEL_ENABLED", "1").strip().lower()
                in ("1", "true", "yes", "on"),
            "sub_market_funnel_min_score": float(
                os.getenv("SUB_MARKET_FUNNEL_MIN_SCORE", "4") or 4),
            "sub_market_funnel_volume_mult": float(
                os.getenv("SUB_MARKET_FUNNEL_VOLUME_MULT", "1.0") or 1.0),
'''

if config_anchor not in content:
    print("ERROR: config anchor not found")
    exit(1)

content = content.replace(config_anchor, config_addition, 1)

signal_anchor = '''        timing = self._sub_market_entry_timing(frames, candidate, signal, cfg)
        if not timing.get("ok"):
            logger.debug(
                "Sub-market %s entry delayed: %s", market, timing.get("reason"))
            return None
        signal.update(timing.get("meta") or {})
        signal["timing_reason"] = str(timing.get("reason") or "")
'''

signal_addition = '''        timing = self._sub_market_entry_timing(frames, candidate, signal, cfg)
        if not timing.get("ok"):
            logger.debug(
                "Sub-market %s entry delayed: %s", market, timing.get("reason"))
            return None
        signal.update(timing.get("meta") or {})
        signal["timing_reason"] = str(timing.get("reason") or "")

        funnel = self._sub_market_funnel_confirm(frames, signal, cfg)
        if not funnel.get("ok"):
            logger.debug(
                "Sub-market %s entry delayed: %s", market, funnel.get("reason"))
            return None
        signal.update(funnel.get("meta") or {})
        signal["funnel_reason"] = str(funnel.get("reason") or "")
'''

if signal_anchor not in content:
    print("ERROR: signal anchor not found")
    exit(1)

content = content.replace(signal_anchor, signal_addition, 1)

with open('live/slot_engine.py', 'w') as f:
    f.write(content)

print("Patch applied successfully")
