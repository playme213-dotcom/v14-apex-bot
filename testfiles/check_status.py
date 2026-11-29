import json, os, datetime

state_file = '/home/local-ai/v21/STRATEGY_RESULTS/LOOP_OPTIMIZER_STATE.json'
leaderboard_file = '/home/local-ai/v21/STRATEGY_RESULTS/LOOP_OPTIMIZER_LEADERBOARD.json'

print("=== 5-HOUR CONTINUOUS SWARM OPTIMIZATION STATUS ===")
if os.path.exists(state_file):
    with open(state_file) as f:
        s = json.load(f)
    print(f"Countdown Remaining: {s.get('remaining_time_str')}")
    print(f"Current Iteration:   {s.get('iteration')}")
    print(f"Total Tests Run:     {s.get('total_tests')}")
    print(f"Last Heartbeat:      {s.get('last_updated')}")
else:
    print("State initializing...")

if os.path.exists(leaderboard_file):
    with open(leaderboard_file) as f:
        lb = json.load(f)
    print(f"\nTop Models on Leaderboard: {len(lb)}")
    for item in lb[:3]:
        print(f"Rank #{item['rank']}: Net +${item['net_pnl']:,.2f} (+{item['return_pct']}%), PF {item['profit_factor']}, DD {item['max_drawdown_pct']}%, Trades: {item['trades']}")
else:
    print("\nLeaderboard: Initializing first batch...")
