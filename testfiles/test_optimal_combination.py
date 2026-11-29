import sys
sys.path.insert(0, '/home/local-ai/v21')
from audit_worker1_entry_and_override import sim

print("Testing Optimal Combinations:")
res1 = sim(min_vol=1.40, min_conf=35, override_mode='indiv_only', min_mins_override=5, cooldown_bars=1, min_dist_sl=0.20, max_dist_sl=2.50)
print("Combo 1 (vol 1.40, conf 35, mins 5):", res1)

res2 = sim(min_vol=1.25, min_conf=20, override_mode='indiv_only', min_mins_override=5, cooldown_bars=1, min_dist_sl=0.20, max_dist_sl=2.50)
print("Combo 2 (vol 1.25, conf 20, mins 5):", res2)

res3 = sim(min_vol=1.40, min_conf=45, override_mode='indiv_only', min_mins_override=5, cooldown_bars=1, min_dist_sl=0.20, max_dist_sl=2.50)
print("Combo 3 (vol 1.40, conf 45, mins 5):", res3)

res4 = sim(min_vol=1.60, min_conf=20, override_mode='indiv_only', min_mins_override=5, cooldown_bars=1, min_dist_sl=0.20, max_dist_sl=2.50)
print("Combo 4 (vol 1.60, conf 20, mins 5):", res4)
