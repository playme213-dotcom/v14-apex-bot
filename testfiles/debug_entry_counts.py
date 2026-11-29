from autonomous_master_loop_daemon import MasterSwarmDaemon
import time

d = MasterSwarmDaemon()
d.prepare_data()

# Test several parameters to see why trades are 0 or below 50
p1 = {
    'use_vwap_filter': False,
    'use_stoch_5m': False,
    'use_macd_5m': False,
    'require_15m_bb_filter': False,
    'h1_adx_min': 20,
    'h1_rsi_min': 36,
    'proximity_factor': 0.992,
    'rejection_wick_ratio': 1.2,
    'engulfing_ratio': 0.65,
    'volume_factor': 0.85,
    'tp1_r': 2.0,
    'tp2_r': 3.5,
    'leverage': 3.0,
    'risk_per_trade': 0.035
}
res1 = d.run_simulation(p1)
print(f"P1 (VWAP False): trades={res1[0]}, wr={res1[1]:.1f}%, net={res1[2]:.2f}, pf={res1[3]:.2f}, dd={res1[4]:.2f}%")

p2 = dict(p1)
p2['use_vwap_filter'] = True
res2 = d.run_simulation(p2)
print(f"P2 (VWAP True): trades={res2[0]}, wr={res2[1]:.1f}%, net={res2[2]:.2f}, pf={res2[3]:.2f}, dd={res2[4]:.2f}%")

# Cycle 2 test param
p3 = {
    'be_trigger_r': 1.0,
    'trail_trigger_r': 2.5,
    'trail_lock_r': 1.0,
    'stagnation_mins': 180,
    'tp1_r': 2.0,
    'tp2_r': 3.5,
    'volume_factor': 0.85,
    'leverage': 3.0,
    'risk_per_trade': 0.035
}
res3 = d.run_simulation(p3)
print(f"P3 (Cycle 2 baseline): trades={res3[0]}, wr={res3[1]:.1f}%, net={res3[2]:.2f}, pf={res3[3]:.2f}, dd={res3[4]:.2f}%")
