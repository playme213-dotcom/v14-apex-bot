import sys
sys.path.append('/home/local-ai/v21')
from autonomous_master_loop_daemon import MasterSwarmDaemon
import time

d = MasterSwarmDaemon()
print("Starting run_master_loop with a 15-second cap...")
d.end_time = time.time() + 15
d.run_master_loop()
print("Direct test completed without crashing!")
