with open("/home/local-ai/v21/v14 strategy/V14_12_STRATEGY_DYNAMIC_ROUTER.py") as f:
    code = f.read()

# Update header comment and docstring to reflect strictly positive return filter
header_info = '''"""
Modernized V14 Apex Dynamic Router Engine (Strictly Positive Return Top 4 Architecture)
-----------------------------------------------------------------------------------------
Filtered strictly to strategies audited with NET POSITIVE RETURN over continuous 1-year data:

1. TOP 4 POSITIVE WIN RATE (WR):
   - Cycle DPO Runner (71.70% WR | +$796.15 PnL | 1.291 PF | -10.31% DD)
   - MFI Money Flow Exhaustion (71.43% WR | +$329.19 PnL | 1.131 PF | -5.78% DD)
   - Elder Ray Bear Thrust (67.44% WR | +$2,172.90 PnL | 2.012 PF | -8.04% DD)
   - Ultra Volatility Spike (63.08% WR | +$1,695.75 PnL | 1.337 PF | -13.53% DD)

2. TOP 4 POSITIVE PROFIT RATIO (PR / PF):
   - Elder Ray Bear Thrust (2.012 PF | +$2,172.90 PnL | 67.44% WR | -8.04% DD)
   - Ultra Volatility Spike (1.337 PF | +$1,695.75 PnL | 63.08% WR | -13.53% DD)
   - Cycle DPO Runner (1.291 PF | +$796.15 PnL | 71.70% WR | -10.31% DD)
   - MFI Money Flow Exhaustion (1.131 PF | +$329.19 PnL | 71.43% WR | -5.78% DD)

3. TOP 4 POSITIVE LOWEST DRAWDOWN (DD):
   - MFI Money Flow Exhaustion (-5.78% DD | +$329.19 PnL | 71.43% WR | 1.131 PF)
   - Elder Ray Bear Thrust (-8.04% DD | +$2,172.90 PnL | 67.44% WR | 2.012 PF)
   - Cycle DPO Runner (-10.31% DD | +$796.15 PnL | 71.70% WR | 1.291 PF)
   - Prop Shield VWAS (-12.62% DD | +$100.70 PnL | 60.38% WR | 1.026 PF)

BENCHMARK PERFORMANCE SUMMARY (1-YEAR):
- Top 4 Positive Lowest DD: WR 64.79% | PF 1.288 | PnL +$1,752.49 (+17.52%) | Calmar 0.94
- Top 4 Positive Profit Ratio: WR 62.03% | PF 1.075 | PnL +$516.13 (+5.16%)
- Top 4 Positive Win Rate: WR 62.03% | PF 1.025 | PnL +$172.86 (+1.73%)
"""'''

# Update the modes enum in params:
code = code.replace(
    '"default": "DYNAMIC_ROUTER_12_STRATEGY",\n#       "enum": [\n#         "DYNAMIC_ROUTER_12_STRATEGY",\n#         "TOP4_WIN_RATE_ONLY",\n#         "TOP4_PROFIT_RATIO_ONLY",\n#         "TOP4_LOW_DD_ONLY"\n#       ]',
    '"default": "TOP4_POSITIVE_LOW_DD_ONLY",\n#       "enum": [\n#         "TOP4_POSITIVE_LOW_DD_ONLY",\n#         "TOP4_POSITIVE_PROFIT_RATIO_ONLY",\n#         "TOP4_POSITIVE_WIN_RATE_ONLY",\n#         "ALL_POSITIVE_STRATEGIES_ONLY",\n#         "DYNAMIC_ROUTER_12_STRATEGY"\n#       ]'
)

# Update mode filtering inside _check_for_routed_entry
old_filter = '''        # Filter candidates based on mode
        if self.mode == "TOP4_WIN_RATE_ONLY":
            top4_wr = {'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION', 'ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE'}
            candidates = [c for c in candidates if c[0] in top4_wr]
        elif self.mode == "TOP4_PROFIT_RATIO_ONLY":
            top4_pf = {'ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE', 'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION'}
            candidates = [c for c in candidates if c[0] in top4_pf]
        elif self.mode == "TOP4_LOW_DD_ONLY":
            top4_dd = {'MFI_MONEY_FLOW_EXHAUSTION', 'APEX_POWER_CONFLUENCE', 'ELDER_RAY_BEAR_THRUST', 'CYCLE_DPO_RUNNER'}
            candidates = [c for c in candidates if c[0] in top4_dd]'''

new_filter = '''        # Filter candidates strictly to positive return categories based on mode
        if self.mode == "TOP4_POSITIVE_WIN_RATE_ONLY":
            top4_wr = {'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION', 'ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE'}
            candidates = [c for c in candidates if c[0] in top4_wr]
        elif self.mode == "TOP4_POSITIVE_PROFIT_RATIO_ONLY":
            top4_pf = {'ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE', 'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION'}
            candidates = [c for c in candidates if c[0] in top4_pf]
        elif self.mode == "TOP4_POSITIVE_LOW_DD_ONLY":
            top4_dd = {'MFI_MONEY_FLOW_EXHAUSTION', 'ELDER_RAY_BEAR_THRUST', 'CYCLE_DPO_RUNNER', 'PROP_SHIELD_VWAS'}
            candidates = [c for c in candidates if c[0] in top4_dd]
        elif self.mode == "ALL_POSITIVE_STRATEGIES_ONLY":
            all_pos = {'ELDER_RAY_BEAR_THRUST', 'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION', 'ULTRA_VOLATILITY_SPIKE', 'PROP_SHIELD_VWAS'}
            candidates = [c for c in candidates if c[0] in all_pos]'''

code = code.replace(old_filter, new_filter)

with open("/home/local-ai/v21/v14 strategy/V14_12_STRATEGY_DYNAMIC_ROUTER.py", "w") as f:
    f.write(code)

print("Updated /home/local-ai/v21/v14 strategy/V14_12_STRATEGY_DYNAMIC_ROUTER.py with strictly positive return mode filters!")
