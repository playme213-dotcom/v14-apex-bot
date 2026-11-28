import os

files = [
    '/home/local-ai/Desktop/vultr/v14_multislot_engine.py',
    '/home/local-ai/Desktop/vultr/updates/v14_multislot_engine_nextgen.py'
]

old_entry_header = """    async def allocate_and_enter(self, slot_key: str, current_price: float, lookback_high: float):
        slot = self.slots[slot_key]
        now = time.time()
        if now - slot.last_exit_time < 300:  # 5m cooldown
            return"""

new_entry_header = """    async def allocate_and_enter(self, slot_key: str, current_price: float, lookback_high: float):
        slot = self.slots[slot_key]
        now = time.time()
        
        # 🛡️ STRICT SINGLE-SIGNAL RE-TRIGGER INTERLOCK:
        # 1. Never re-trigger if slot is ALREADY ACTIVE (prevents double entry on same signal)
        if slot.in_position:
            return
            
        # 2. Strict 15-minute post-exit cooldown before this specific signal can fire again
        if now - slot.last_exit_time < 900:  # 15m post-exit safety lockout
            return"""

for f_path in files:
    with open(f_path, 'r') as f:
        content = f.read()
    if old_entry_header in content:
        content = content.replace(old_entry_header, new_entry_header)
        with open(f_path, 'w') as f:
            f.write(content)
        print(f"Applied strict re-trigger safety interlock to {f_path}")
    else:
        print(f"Old header pattern not found in {f_path}")

print("Safety interlock successfully added!")
