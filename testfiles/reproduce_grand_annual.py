import subprocess
out = subprocess.check_output(['python3', '/home/local-ai/v21/run_grand_annual_swarm_engine.py'], stderr=subprocess.STDOUT).decode()
print("\n".join(out.split("\n")[:40]))
