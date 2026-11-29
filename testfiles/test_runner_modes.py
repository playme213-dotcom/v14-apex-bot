import os, sys, json
from pathlib import Path
import pandas as pd
from local_gate_runtime_engine import LocalGateRuntime, RuntimeConfig, load_strategy

def run_test(mode_name, max_bars=15000):
    strat_path = Path('/home/local-ai/v21/v14 strategy/V14_P3_LOG_SHADOW_HANDOFF_FIXED.py')
    one_m = Path('/home/local-ai/v21/SOL_USDT_1m_verified.csv')
    one_h = Path('/home/local-ai/v21/SOL_USDT_1h_verified.csv')
    
    cfg = RuntimeConfig(initial_equity=1000.0, leverage=3, fee_rate=0.00035, slippage_bps=1.0, max_bars=max_bars, verbose=False)
    rt = LocalGateRuntime(one_m=one_m, one_h=one_h, cfg=cfg, strategy_path=strat_path)
    
    params = {
        'market': 'SOL_USDT',
        'settle': 'usdt',
        'interval': '1m',
        'indicator_interval': '1h',
        'min_confidence': 40,
        'base_leverage': 3,
        'dynamic_leverage_enabled': True
    }
    
    StrategyClass = load_strategy(strat_path)
    rt.run(StrategyClass, params)
    
    trades = [e for e in rt.events if e.get('event') == 'ORDER_FILL']
    closed_trades = [e for e in trades if e.get('closed_size', 0) > 0]
    wins = [e for e in closed_trades if e.get('pnl_usdt', 0) > 0]
    wr = (len(wins) / len(closed_trades) * 100.0) if closed_trades else 0.0
    
    print(f"=== RESULT: {mode_name} ({max_bars} bars) ===")
    print(f"Ending Equity  : ${rt.equity:.2f}")
    print(f"Realized PnL   : ${rt.realized_pnl:.2f}")
    print(f"Fees           : ${rt.fees:.2f}")
    print(f"Total Fills    : {len(trades)}")
    print(f"Closed Trades  : {len(closed_trades)}")
    print(f"Win Rate       : {wr:.2f}% ({len(wins)}W / {len(closed_trades)-len(wins)}L)")
    print(f"Current Pos    : {rt.position.size:.4f}")
    print("="*50)

if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else 'GLOBAL_CALMAR_CHAMPION'
    bars = int(sys.argv[2]) if len(sys.argv) > 2 else 10000
    run_test(mode, bars)
