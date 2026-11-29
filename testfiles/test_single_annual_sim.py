import time
from autonomous_master_loop_daemon import MasterSwarmDaemon

d = MasterSwarmDaemon()
d.prepare_data()

params = {
    'h4_slope_threshold': -0.02,
    'require_1d_slope_neg': True,
    'daily_rvol_min': 0.0,
    'h1_adx_min': 22,
    'h1_rsi_min': 36,
    'lookback_bars': 60,
    'proximity_factor': 0.992,
    'rejection_wick_ratio': 1.2,
    'engulfing_ratio': 0.65,
    'volume_factor': 0.85,
    'use_rolling_vwap': True,
    'use_15m_pctb': False,
    'use_15m_cmf': False,
    'use_15m_obv': False,
    'use_5m_stoch': True,
    'use_vw_macd': False,
    'be_trigger_r': 1.0,
    'be_lock_r': 0.0,
    'tp1_r': 2.0,
    'tp2_r': 3.5,
    'trail_trigger_r': 2.5,
    'trail_lock_r': 1.0,
    'stagnation_mins': 180,
    'cooldown_mins': 90,
    'leverage': 3.0,
    'risk_per_trade': 0.035
}

t0 = time.time()
res = d.run_simulation(params)
t1 = time.time()
print(f"Annual simulation time: {t1 - t0:.2f}s | Result: {res}")
