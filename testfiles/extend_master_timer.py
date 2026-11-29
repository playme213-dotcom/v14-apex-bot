import json
import time
from datetime import datetime, timezone

STATE_FILE = '/home/local-ai/v21/STRATEGY_RESULTS/LOOP_OPTIMIZER_STATE.json'
FIVE_HOURS = 5 * 3600

with open(STATE_FILE, 'r') as f:
    state = json.load(f)

# Extend end_time by 5 hours (18,000s) from now or current end_time
current_end = state.get('end_time', time.time())
now = time.time()
new_end_time = max(current_end, now) + FIVE_HOURS

state['end_time'] = new_end_time
remaining_secs = new_end_time - now
state['remaining_secs'] = remaining_secs
state['remaining_time_str'] = f"{int(remaining_secs // 3600)}h {int((remaining_secs % 3600) // 60)}m {int(remaining_secs % 60)}s"
state['last_updated'] = datetime.now(timezone.utc).isoformat()
state['extension_note'] = f"Master Agent extended search duration by +5 hours at {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}"

with open(STATE_FILE, 'w') as f:
    json.dump(state, f, indent=2)

print(f"Successfully extended master loop timer by +5 hours!")
print(f"New Countdown: {state['remaining_time_str']}")
print(f"Target Completion Time: {datetime.fromtimestamp(new_end_time, tz=timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}")
