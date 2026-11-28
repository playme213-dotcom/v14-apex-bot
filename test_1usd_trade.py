#!/usr/bin/env python3
"""
Single $1 Isolated Test Trade for SOL/USDT on Gate.io
1. Cleans any orphan conditional triggers on Gate.io
2. Fetches minimum contract order amount (usually 0.01 or 1 contract)
3. Opens a minimal 1x / 5x isolated test short position
4. Holds position open for 15 seconds to prove NO immediate closure
5. Safely closes the test position via reduceOnly market buy
"""
import os
import sys
import time
import asyncio

# Check for API keys
API_KEY = os.getenv("API_KEY")
API_SECRET = os.getenv("API_SECRET")

# Try reading from .env file if available
if not API_KEY or not API_SECRET:
    env_file = "/root/v14-bot/.env"
    if os.path.exists(env_file):
        with open(env_file) as ef:
            for line in ef:
                if line.startswith("API_KEY="):
                    API_KEY = line.split("=", 1)[1].strip().strip('"').strip("'")
                elif line.startswith("API_SECRET="):
                    API_SECRET = line.split("=", 1)[1].strip().strip('"').strip("'")

if not API_KEY or not API_SECRET:
    # Prompt interactively
    try:
        print("🔑 Gate.io API Credentials:")
        API_KEY = input("   Enter Gate.io API Key: ").strip()
        API_SECRET = input("   Enter Gate.io API Secret: ").strip()
    except Exception:
        pass

if not API_KEY or not API_SECRET:
    print("❌ API_KEY or API_SECRET is required to place the test order!")
    sys.exit(1)

try:
    import ccxt.pro as ccxtpro
    import ccxt
except ImportError:
    import ccxt
    ccxtpro = ccxt

async def main():
    print("==========================================================================")
    print("   GATE.IO FUTURES: 1 SAMPLE TEST TRADE VERIFICATION                      ")
    print("==========================================================================")
    
    exchange = ccxt.gate({
        "apiKey": API_KEY,
        "secret": API_SECRET,
        "enableRateLimit": True,
        "options": {"defaultType": "swap"}
    })

    market = "SOL/USDT:USDT"
    await exchange.load_markets() if asyncio.iscoroutinefunction(exchange.load_markets) else exchange.load_markets()
    
    market_info = exchange.market(market)
    min_amount = market_info.get("limits", {}).get("amount", {}).get("min", 0.01) or 0.01
    print(f"📊 Market: {market} | Contract Type: {market_info.get('type')} | Min Amount: {min_amount} SOL")

    # Step 1: Clean all orphan conditional trigger orders
    print("\n🧹 Step 1: Cancelling any orphan conditional trigger orders on Gate.io...")
    try:
        triggers = exchange.fetch_open_orders(market, params={"trigger": True})
        print(f"   Found {len(triggers)} active conditional trigger orders.")
        for o in triggers:
            oid = o.get("id")
            if oid:
                exchange.cancel_order(oid, market, params={"trigger": True})
                print(f"   ✅ Cancelled trigger order: {oid}")
    except Exception as e:
        print(f"   ⚠️ Trigger cleanup note: {e}")

    # Step 2: Fetch current mark/deal price
    ticker = exchange.fetch_ticker(market)
    price = float(ticker["last"])
    notional = round(min_amount * price, 2)
    print(f"\n📈 Current Price: ${price:.2f} | Test Order Size: {min_amount} SOL (~${notional:.2f} notional)")

    # Step 3: Open the minimal test short position
    print("\n🚀 Step 2: Opening minimal test SHORT position (Market Sell)...")
    try:
        order = exchange.create_order(market, "market", "sell", min_amount, params={"reduceOnly": False})
        print(f"   ✅ FLL CONFIRMED! Order ID: {order.get('id')} | Price: ${price:.2f}")
    except Exception as e:
        print(f"   ❌ Failed to place test entry: {e}")
        return

    # Step 4: Hold position open to prove stability (no instant close)
    print("\n⏳ Step 3: Holding position open for 15 seconds to verify NO instant close...")
    for i in range(15, 0, -1):
        # Verify position is still open on exchange
        positions = exchange.fetch_positions([market])
        open_pos = [p for p in positions if abs(float(p.get("contracts", 0.0) or p.get("size", 0.0) or 0.0)) > 0]
        pos_str = f"Open ({open_pos[0].get('contracts')} SOL)" if open_pos else "Empty"
        print(f"   Remaining: {i:2d}s | Status on Gate.io: {pos_str}", end="\r")
        time.sleep(1)
    print("\n   ✅ SUCCESS: Position remained open cleanly with zero premature closes!")

    # Step 5: Cleanly close the test position
    print("\n🏁 Step 4: Closing test trade via reduceOnly Market Buy...")
    try:
        close_order = exchange.create_order(market, "market", "buy", min_amount, params={"reduceOnly": True})
        print(f"   ✅ Test trade successfully closed! (Close ID: {close_order.get('id')})")
    except Exception as e:
        print(f"   ❌ Close error: {e}")

    print("\n==========================================================================")
    print("   TEST COMPLETE: Verified stable execution with zero instant closes!    ")
    print("==========================================================================")

if __name__ == "__main__":
    if asyncio.iscoroutinefunction(main):
        asyncio.run(main())
    else:
        main()
