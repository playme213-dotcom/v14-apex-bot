import re

files = [
    '/home/local-ai/Desktop/vultr/v14_multislot_engine.py',
    '/home/local-ai/Desktop/vultr/updates/v14_multislot_engine_nextgen.py'
]

for file_path in files:
    with open(file_path, 'r') as f:
        code = f.read()

    # 1. Replace the flawed sizing formula with exact notional and risk calculation
    old_sizing = """        # Sizing: uses the full available budget dynamically
        # Clamped safely to usable margin * leverage
        usable_capital = self.account_equity * assigned_budget_pct
        risk_dollars = usable_capital * 0.045  # 4.5% risk on allocated share
        target_qty = round(((risk_dollars / sl_dist) * slot.max_lev) / current_price, 2)
        
        # Never exceed 90% of available notional to avoid margin call
        max_allowed_qty = round((usable_capital * slot.max_lev * 0.90) / current_price, 2)
        target_qty = min(target_qty, max_allowed_qty)"""

    new_sizing = """        # EXACT NOTIONAL & RISK SIZING (5x Isolated Math):
        # 1. Allocated margin from portfolio equity
        allocated_margin = self.account_equity * assigned_budget_pct
        # 2. Maximum safe notional at slot leverage (clamped to 90% to guarantee isolated margin buffer)
        max_safe_notional = allocated_margin * slot.max_lev * 0.90
        # 3. Dollar risk at Stop Loss (e.g. slot.risk_pct on allocated margin)
        risk_dollars = allocated_margin * slot.risk_pct
        # 4. Quantity derived strictly from Stop Loss distance: Size = Risk$ / SL_Dist$
        risk_based_qty = risk_dollars / sl_dist
        # 5. Cap quantity to isolated leverage notional ceiling:
        max_notional_qty = max_safe_notional / current_price
        target_qty = round(min(risk_based_qty, max_notional_qty), 2)
        
        target_notional = round(target_qty * current_price, 2)
        margin_required = round(target_notional / slot.max_lev, 2)"""

    if old_sizing in code:
        code = code.replace(old_sizing, new_sizing)
        print(f"Replaced sizing formula in {file_path}")
    else:
        print(f"Old sizing not found in {file_path}")

    # 2. Update dashboard log print
    old_log = 'dash_logger.info(f"   Size: {target_qty} SOL | Entry: ${current_price:.2f} | Leverage: {slot.max_lev}x")'
    new_log = 'dash_logger.info(f"   Size: {target_qty} SOL (${target_notional:,.2f} Notional | ${margin_required:,.2f} Margin) | Entry: ${current_price:.2f} | Leverage: {slot.max_lev}x Isolated")'
    if old_log in code:
        code = code.replace(old_log, new_log)
        print(f"Updated log string in {file_path}")

    # 3. Ensure leverage call is executed safely on startup in v14_multislot_engine.py as well
    if "set_leverage(5" not in code:
        target_load = "await self.exchange.load_markets()"
        replacement_load = """await self.exchange.load_markets()
        
        # Explicitly configure 5x ISOLATED leverage on Gate.io
        try:
            await self.exchange.set_leverage(5, self.market, params={"marginMode": "isolated"})
            dash_logger.info("🛡️ [EXCHANGE MARGIN CONFIG] Successfully configured 5x ISOLATED leverage on Gate.io!")
        except Exception as e:
            dash_logger.warning(f"⚠️ [EXCHANGE MARGIN CONFIG] Could not set 5x isolated on exchange: {e}")"""
        if target_load in code:
            code = code.replace(target_load, replacement_load, 1)
            print(f"Added 5x isolated startup call in {file_path}")

    with open(file_path, 'w') as f:
        f.write(code)

print("All engines updated successfully!")
