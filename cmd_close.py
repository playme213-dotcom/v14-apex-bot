#!/usr/bin/env python3
"""
CLI Tool & Tmux Shortcut Handler for V14 Multi-Slot Engine.
Sends manual control and close commands to the running bot engine via Unix socket or command queue.
Usage:
    python3 cmd_close.py 1        # Close Slot 1
    python3 cmd_close.py 7        # Close Slot 7
    python3 cmd_close.py broker   # Close all broker positions
    python3 cmd_close.py clear    # Clear/reset all statistics (PnL, WR, trade counts)
"""

import sys
import os
import json
import socket

SOCK_PATH = "/tmp/v14_engine.sock"
CMD_FILE = "/root/v14-bot/cmd_trigger.txt"

def send_command(action_data: dict) -> dict:
    # 1. Try Unix socket for sub-millisecond response
    if os.path.exists(SOCK_PATH):
        try:
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.settimeout(2.0)
            client.connect(SOCK_PATH)
            client.sendall(json.dumps(action_data).encode("utf-8") + b"\n")
            raw_resp = client.recv(4096)
            client.close()
            if raw_resp:
                return json.loads(raw_resp.decode("utf-8").strip())
        except Exception:
            pass

    # 2. Fallback to command file queue if socket unavailable
    try:
        os.makedirs(os.path.dirname(CMD_FILE), exist_ok=True)
        with open(CMD_FILE, "a") as f:
            f.write(json.dumps(action_data) + "\n")
        return {"status": "queued", "message": f"Command queued via file: {action_data}"}
    except Exception as e:
        return {"status": "error", "message": f"Failed to deliver command: {e}"}

def main():
    if len(sys.argv) < 2:
        print("Usage: python3 cmd_close.py <slot_number 1-7 | broker | clear> [--force | -f]")
        sys.exit(1)

    args = [a.strip().lower() for a in sys.argv[1:]]
    force = ("--force" in args or "-f" in args)
    target = [a for a in args if a not in ("--force", "-f")][0] if any(a not in ("--force", "-f") for a in args) else ""

    if target in ("broker", "all", "panic"):
        res = send_command({"action": "close_broker", "force": force})
        status = res.get("status", "")
        if status == "pending_confirmation":
            print(f"⚠️  [CONFIRMATION REQUIRED] {res.get('message', res)}")
            print("   Repeat the command within 3s or pass --force / -f to proceed.")
        else:
            print(f"🛑 [CLOSE BROKER] {res.get('message', res)}")
    elif target in ("clear", "reset", "stats", "cs", "clear_stats", "reset_stats", "clear stats"):
        res = send_command({"action": "clear_stats", "force": force})
        status = res.get("status", "")
        if status == "pending_confirmation":
            print(f"⚠️  [CONFIRMATION REQUIRED] {res.get('message', res)}")
            print("   Repeat the command within 3s or pass --force / -f to proceed.")
        else:
            print(f"✨ [CLEAR STATS] {res.get('message', res)}")
    else:
        try:
            slot_no = int(target)
            if 1 <= slot_no <= 7:
                res = send_command({"action": "close_slot", "slot": slot_no, "force": force})
                print(f"🚪 [CLOSE SLOT {slot_no}] {res.get('message', res)}")
            else:
                print(f"❌ Invalid slot number {slot_no}. Must be 1 to 7 (slot 8 is long-only).")
                sys.exit(1)
        except ValueError:
            print(f"❌ Unrecognized target '{target}'. Use 1-7, 'broker', or 'clear'.")
            sys.exit(1)

if __name__ == "__main__":
    main()
