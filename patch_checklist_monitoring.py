import os

files = [
    '/home/local-ai/Desktop/vultr/v14_multislot_engine.py',
    '/home/local-ai/Desktop/vultr/updates/v14_multislot_engine_nextgen.py'
]

old_block = """        dash_logger.info("-------------------------- [SLOT BUDGET STATUS] -------------------------")
        for key, s in self.slots.items():
            if s.in_position:
                unrealized = s.entry_price - self.current_price
                r_mult = unrealized / (s.sl_dist + 1e-9)
                pnl_pct = (unrealized / s.entry_price) * s.max_lev * 100.0
                elapsed = (now - s.entry_time) / 60.0
                be_label = "LOCKED" if s.be_active else "PENDING"
                tp1_label = "HIT" if s.tp1_hit else f"${s.tp1_price:.2f}"
                # Active Position: Shows post-trigger PnL progress toward TP1/TP2
                tp1_dist = s.entry_price - s.tp1_price
                curr_progress_pct = (unrealized / (tp1_dist + 1e-9)) * 100.0
                dash_logger.info(
                    f"  🟢 [{key}] {s.name:<24} | Progress: {curr_progress_pct:+.1f}% of TP1 | "
                    f"PnL: {pnl_pct:+.2f}% ({r_mult:+.2f}R) | SL: ${s.sl_price:.2f} | "
                    f"TP1: {tp1_label} | TP2: ${s.tp2_price:.2f} | Age: {elapsed:.1f}m"
                )"""

new_block = """        dash_logger.info("-------------------------- [ACTIVE POSITIONS CHECKLIST] -------------------------")
        if len(active_slots) > 0:
            for key, s in self.slots.items():
                if s.in_position:
                    unrealized = s.entry_price - self.current_price
                    r_mult = unrealized / (s.sl_dist + 1e-9)
                    pnl_pct = (unrealized / s.entry_price) * s.max_lev * 100.0
                    elapsed = (now - s.entry_time) / 60.0
                    pos_notional = s.size * self.current_price
                    
                    # Safety Checklist: verifies whether conditional SL & TP orders are registered on exchange
                    sl_check = f"✅ SL ARMED (${s.sl_price:.2f})" if s.stop_order_id else "❌ NO SL ORDER"
                    tp_check = f"✅ TP ARMED (${s.tp2_price:.2f})" if s.tp2_order_id else "❌ NO TP ORDER"
                    
                    tp1_label = "HIT" if s.tp1_hit else f"${s.tp1_price:.2f}"
                    tp1_dist = s.entry_price - s.tp1_price
                    curr_progress_pct = (unrealized / (tp1_dist + 1e-9)) * 100.0
                    
                    dash_logger.info(
                        f"  🟢 [{key}] {s.name:<22} | Size: {s.size:.2f} SOL (${pos_notional:,.1f}) | "
                        f"PnL: {pnl_pct:+.2f}% ({r_mult:+.2f}R) | {sl_check} | {tp_check} | Age: {elapsed:.1f}m"
                    )
        else:
            dash_logger.info("  🛡️ NO ACTIVE POSITIONS (All 10 slots standby, cash margin 100% liquid)")

        dash_logger.info("-------------------------- [SLOT PROXIMITY & SPECTRUM] -------------------------")
        for key, s in self.slots.items():
            if s.in_position:
                pass  # Already detailed above in active checklist"""

for f_path in files:
    with open(f_path, 'r') as f:
        content = f.read()
    if old_block in content:
        content = content.replace(old_block, new_block)
        with open(f_path, 'w') as f:
            f.write(content)
        print(f"Successfully integrated Position Size and Safety Checklist into {f_path}")
    else:
        print(f"Old block not found in {f_path}")

print("Checklist enhancement complete!")
