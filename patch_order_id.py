import os

files = [
    '/home/local-ai/Desktop/vultr/v14_multislot_engine.py',
    '/home/local-ai/Desktop/vultr/updates/v14_multislot_engine_nextgen.py'
]

for f_path in files:
    with open(f_path, 'r') as f:
        content = f.read()

    # 1. Add order_id to StrategySlot
    old_slot_vars = """        self.stop_order_id = None
        self.tp2_order_id = None
        self.proximity_pct = 0.0"""
    
    new_slot_vars = """        self.order_id = None       # Gate.io Exchange Order/Position ID
        self.stop_order_id = None
        self.tp2_order_id = None
        self.proximity_pct = 0.0"""

    if old_slot_vars in content:
        content = content.replace(old_slot_vars, new_slot_vars)
        print(f"Added order_id attribute to {f_path}")

    # Add reset for order_id
    old_reset = """        self.last_exit_time = time.time()
        self.stop_order_id = None
        self.tp2_order_id = None"""

    new_reset = """        self.last_exit_time = time.time()
        self.order_id = None
        self.stop_order_id = None
        self.tp2_order_id = None"""

    if old_reset in content:
        content = content.replace(old_reset, new_reset)

    # 2. Capture the return order ID upon entry order execution
    old_entry_exec = """        if not self.dry_run:
            try:
                await self.exchange.create_order(self.market, "market", "sell", target_qty, params={"reduceOnly": False})
            except Exception as e:
                logger.error(f"Live entry failed: {e}")
                return"""

    new_entry_exec = """        entry_order_id = f"paper-{int(now)}"
        if not self.dry_run:
            try:
                order_res = await self.exchange.create_order(self.market, "market", "sell", target_qty, params={"reduceOnly": False})
                entry_order_id = str(order_res.get("id", ""))
                dash_logger.info(f"📝 [{slot_key}] Gate.io Market Order Executed! Position Order ID: {entry_order_id}")
            except Exception as e:
                logger.error(f"Live entry failed: {e}")
                return"""

    if old_entry_exec in content:
        content = content.replace(old_entry_exec, new_entry_exec)
        print(f"Captured entry_order_id in {f_path}")

    # Set slot.order_id
    old_slot_set = """        slot.size = target_qty
        slot.entry_time = now"""

    new_slot_set = """        slot.order_id = entry_order_id
        slot.size = target_qty
        slot.entry_time = now"""

    if old_slot_set in content:
        content = content.replace(old_slot_set, new_slot_set)

    # 3. Post the Position/Order ID directly on the live dashboard checklist
    old_dash_log = 'dash_logger.info(\n                        f"  🟢 [{key}] {s.name:<22} | Size: {s.size:.2f} SOL (${pos_notional:,.1f}) | "'
    new_dash_log = 'id_str = f"ID: {s.order_id}" if s.order_id else "ID: Pending"\n                    dash_logger.info(\n                        f"  🟢 [{key}] {s.name:<20} | {id_str} | Size: {s.size:.2f} SOL (${pos_notional:,.1f}) | "'

    if old_dash_log in content:
        content = content.replace(old_dash_log, new_dash_log)
        print(f"Updated live dashboard to display Position Order ID in {f_path}")

    with open(f_path, 'w') as f:
        f.write(content)

print("Position Order ID monitoring integrated successfully!")
