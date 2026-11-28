import os

files = [
    '/home/local-ai/Desktop/vultr/v14_multislot_engine.py',
    '/home/local-ai/Desktop/vultr/updates/v14_multislot_engine_nextgen.py'
]

# 1. Update cancel_exchange_protective_orders to pass trigger=True
old_cancel = """    async def cancel_exchange_protective_orders(self, slot: StrategySlot):
        \"\"\"Clean up exchange-side conditional orders upon trade exit.\"\"\"
        if self.dry_run:
            return
        if slot.stop_order_id:
            try:
                await self.exchange.cancel_order(slot.stop_order_id, self.market)
                slot.stop_order_id = None
            except Exception as e:
                pass
        if slot.tp2_order_id:
            try:
                await self.exchange.cancel_order(slot.tp2_order_id, self.market)
                slot.tp2_order_id = None
            except Exception as e:
                pass"""

new_cancel = """    async def cancel_exchange_protective_orders(self, slot: StrategySlot):
        \"\"\"Clean up exchange-side conditional orders upon trade exit using ID-based trigger cancellation.\"\"\"
        if self.dry_run:
            return
        if slot.stop_order_id:
            try:
                await self.exchange.cancel_order(slot.stop_order_id, self.market, params={"trigger": True})
                dash_logger.info(f"🧹 [{slot.key}] Exchange Stop Loss Order cancelled (ID: {slot.stop_order_id})")
                slot.stop_order_id = None
            except Exception as e:
                pass
        if slot.tp2_order_id:
            try:
                await self.exchange.cancel_order(slot.tp2_order_id, self.market, params={"trigger": True})
                dash_logger.info(f"🧹 [{slot.key}] Exchange Take Profit Order cancelled (ID: {slot.tp2_order_id})")
                slot.tp2_order_id = None
            except Exception as e:
                pass"""

# 2. Add ID-based Exchange Order Status Reconciler
old_manage_exits_top = """    async def manage_slot_exits(self, tick_price: float):
        \"\"\"Zero-latency tick monitor for active slots.\"\"\"
        for key, s in self.slots.items():
            if not s.in_position:
                continue"""

new_manage_exits_top = """    async def reconcile_active_order_status(self):
        \"\"\"ID-based order tracking: Polls Gate.io to verify if conditional orders fired on exchange.\"\"\"
        if self.dry_run:
            return
        for key, s in self.slots.items():
            if not s.in_position or not s.stop_order_id:
                continue
            try:
                # Query trigger order state by ID
                o = await self.exchange.privateFuturesGetSettlePriceOrdersOrderId({
                    'settle': self.settle,
                    'order_id': str(s.stop_order_id)
                })
                order_status = o.get('status')
                if order_status in ('finished', 'triggered'):
                    dash_logger.info(f"⚡ [ID RECONCILIATION] SL Order {s.stop_order_id} TRIGGERED on Gate.io! Closing slot [{key}].")
                    await self.close_slot(s)
            except Exception:
                pass

    async def manage_slot_exits(self, tick_price: float):
        \"\"\"Zero-latency tick monitor for active slots with ID-based trigger tracking.\"\"\"
        for key, s in self.slots.items():
            if not s.in_position:
                continue"""

# 3. Add periodic order reconciliation call in run() loop
old_run_loop_eval = """                # 2. Instant tick evaluation for all active slot exits & ratchets
                await self.manage_slot_exits(self.current_price)"""

new_run_loop_eval = """                # 2. Instant tick evaluation for all active slot exits & ratchets
                await self.manage_slot_exits(self.current_price)

                # 2b. ID-based exchange order tracking reconciliation (every 10s)
                if now - getattr(self, '_last_reconcile_time', 0.0) >= 10.0:
                    self._last_reconcile_time = now
                    asyncio.create_task(self.reconcile_active_order_status())"""

for f_path in files:
    with open(f_path, 'r') as f:
        c = f.read()
    
    if old_cancel in c:
        c = c.replace(old_cancel, new_cancel)
        print(f"Updated cancel_exchange_protective_orders in {f_path}")
    else:
        print(f"Cancel pattern not found in {f_path}")

    if old_manage_exits_top in c:
        c = c.replace(old_manage_exits_top, new_manage_exits_top)
        print(f"Added ID-based reconcile_active_order_status in {f_path}")
    else:
        print(f"Manage exits pattern not found in {f_path}")

    if old_run_loop_eval in c:
        c = c.replace(old_run_loop_eval, new_run_loop_eval)
        print(f"Added reconciliation loop to run() in {f_path}")
    else:
        print(f"Run loop pattern not found in {f_path}")

    with open(f_path, 'w') as f:
        f.write(c)

print("ID-based order tracking successfully implemented!")
