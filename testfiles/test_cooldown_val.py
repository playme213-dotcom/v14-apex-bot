import sys
sys.path.append('/home/local-ai/v21')
from autonomous_master_loop_daemon import MasterSwarmDaemon

d = MasterSwarmDaemon()
d.prepare_data()

# Let's test with cooldown 90
orig_run_sim = d.run_simulation
def run_sim_90(params):
    # monkey patch cooldown in function or test
    pass

