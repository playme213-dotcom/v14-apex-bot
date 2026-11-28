#!/usr/bin/env python3
import os, sys, getpass

print("="*60)
print("     V14 MULTI-SLOT CCXT REALTIME TRADING ENGINE")
print("="*60)

mode = input("Select Execution Mode [1: DRY RUN (Paper), 2: LIVE EXECUTION]: ").strip()

dry_run = True
api_key = ""
api_secret = ""

if mode == "2":
    print("\n[CAUTION] You selected LIVE EXECUTION with real funds!")
    confirm = input("Are you sure? (type 'LIVE' to continue): ").strip()
    if confirm != "LIVE":
        print("Live trading cancelled. Exiting.")
        sys.exit(0)
    
    api_key = input("\nEnter your Gate.io API Key: ").strip()
    api_secret = getpass.getpass("Enter your Gate.io API Secret (hidden): ").strip()
    
    if not api_key or not api_secret:
        print("API Key and Secret cannot be empty. Exiting.")
        sys.exit(1)
    dry_run = False
    print("\nAPI credentials accepted securely in memory.")
else:
    print("\nRunning in safe DRY RUN (Paper Trading) mode.")
    dry_run = True

# Prompt for Isolated Leverage (Default: 5x)
lev_input = input("\nEnter Desired Leverage (e.g. 5 for 5x, 3 for 3x) [Default: 5]: ").strip()
try:
    leverage = int(lev_input) if lev_input else 5
except ValueError:
    leverage = 5
print(f"Trading Leverage configured to: {leverage}x ISOLATED\n")

# Export environment variables for the engine process
os.environ["DRY_RUN"] = "false" if not dry_run else "true"
os.environ["LEVERAGE"] = str(leverage)
if not dry_run:
    os.environ["GATE_API_KEY"] = api_key
    os.environ["GATE_API_SECRET"] = api_secret

# Launch the engine
engine_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "v14_multislot_engine.py")
os.execv(sys.executable, [sys.executable, engine_path])
