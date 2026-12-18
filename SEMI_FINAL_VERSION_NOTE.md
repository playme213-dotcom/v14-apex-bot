SEMI-FINAL VERSION NOTE
=====================

BEST BOOK (committed, honest fees):
ladder_nosp: +22.53%, PF 1.41, DD 14.53%, WR 53.1%, 2,721 trades, fees $1,860

BASELINE (honest fees, legacy exits):
honest_ctrl: +17.54%, PF 1.351, DD 16.31%, 2,721 trades, fees $1,870

ENTRY TIMING CHANGES (uncommitted, in for_improvement/slot_engine.py):
1. ENTRY_MIN_SL_PCT = 0.05  -- min stop = 5% of price
2. ENTRY_4H_BIAS_ENABLED = true  -- short only when h4_valid (4H bearish)
3. ENTRY_4H_ST_CONFIRM = false  -- optional 4H SuperTrend confirm
4. ENTRY_4H_BOLL_CONFIRM = false  -- optional 4H Bollinger confirm

NOT YET IMPLEMENTED:
- 4H Fibonacci retracement levels as entry zones
- 4H ATR stop (3-5x ATR) instead of 10x ATR on lower timeframe
- Lower-TF strategy trigger at fib level + bearish 4H bias

HOW TO TEST (full-year, ~1 hour):
cd /home/local-ai/Desktop/vultr
STRATS="BB_UPPER_REJECT CARTER_SQZ CVD_ACCEL_SNIPER DONCHIAN_FAIL OBI_ROUND_25 PROP_VWAS TAKER_DELTA_BURST FT_STOCH HILBERT_CREST"
python3 slot_engine_offline_testing.py --engine live --strategy-dir live/strategies $STRATS --equity 10000 --cache sim/cache/sol_1y_v14_features.npz --short-sl-4h-atr 10 --run-id semifinal_v1 --quiet

GUARDRAILS:
- Short/bear priority only
- Never trust fee-free backtests
- Keep VERSION, live/version.md, live/MANIFEST.sha256 in sync
- Do NOT push or deploy; DRY_RUN=false means paper/backtest only
