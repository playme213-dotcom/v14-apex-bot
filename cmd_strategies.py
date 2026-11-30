#!/usr/bin/env python3
"""Live strategy menu for the running V14 slot engine.

Run from a shell:
    python3 cmd_strategies.py

Or from tmux: Ctrl+b then G opens this menu in a popup.
"""
from __future__ import annotations

import json
import os
import socket
import sys

SOCK_PATH = "/tmp/v14_engine.sock"
SORTS = {
    "w": ("Win rate", lambda r: (-float(r.get("win_rate", 0)), r["key"])),
    "d": ("Drawdown", lambda r: (float(r.get("max_dd", 0)), r["key"])),
    "r": ("TP2 reward/risk", lambda r: (-float(r.get("tp2_r", 0)), -float(r.get("tp1_r", 0)), r["key"])),
}


def send(action: str, **payload) -> dict:
    request = {"action": action, **payload}
    if not os.path.exists(SOCK_PATH):
        return {"status": "error", "message": "Engine control socket is not available"}
    try:
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(3.0)
        client.connect(SOCK_PATH)
        client.sendall(json.dumps(request).encode("utf-8") + b"\n")
        raw = client.recv(65536)
        client.close()
        return json.loads(raw.decode("utf-8").strip()) if raw else {"status": "error"}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


def rows() -> list[dict]:
    response = send("strategy_list_all")
    if response.get("status") != "ok":
        print(f"\nCannot load live strategies: {response.get('message', response)}\n")
        return []
    return response.get("strategies", [])


def render(strategies: list[dict], sort_key: str = "") -> None:
    label = SORTS[sort_key][0] if sort_key in SORTS else "default"
    print("\n" + "=" * 96)
    print(" LIVE STRATEGY MENU")
    enabled = sum(1 for row in strategies if row.get("enabled"))
    print(f" Enabled: {enabled}/{len(strategies)} | Sort: {label}")
    print(" [W] Win rate  [D] Drawdown  [R] Reward/Risk  [F] Refresh  [A] All on  [X] All off  [Q] Close")
    print("=" * 96)
    if not strategies:
        print(" No live strategies registered.")
    for index, row in enumerate(strategies, 1):
        state = "ON " if row.get("enabled") else "OFF"
        open_tag = " OPEN" if row.get("in_position") else ""
        print(f" [{index:2d}] {state} {row['key']:20s} T{row['tier']} "
              f"WR={row.get('win_rate', 0):5.1f}% DD={row.get('max_dd', 0):4.1f}% "
              f"R={row.get('tp1_r', 0):g}/{row.get('tp2_r', 0):g}{open_tag}")
    print("=" * 96)


def main() -> int:
    selected: list[dict] = []
    sort_key = ""
    while True:
        if not selected:
            selected = rows()
        ordered = sorted(selected, key=SORTS[sort_key][1]) if sort_key else selected
        render(ordered, sort_key)
        raw = input("Toggle by number | [W] WR [D] DD [R] R/R [A] All on [X] All off [F] Refresh [Q] Close: ").strip().lower()
        if not raw:
            selected = []
            continue
        if raw in ("q", "quit", "exit"):
            return 0
        if raw == "f":
            selected = []
            continue
        if raw in SORTS:
            sort_key = raw
            continue
        if raw in ("a", "all"):
            response = send("strategy_enable_all")
            print(f"\n{response.get('message', response)}\n")
            selected = []
            continue
        if raw in ("x", "all off"):
            response = send("strategy_disable_all")
            print(f"\n{response.get('message', response)}\n")
            selected = []
            continue
        if not raw.isdigit() or not 1 <= int(raw) <= len(ordered):
            print("Invalid strategy number.")
            continue
        row = ordered[int(raw) - 1]
        action = "strategy_disable" if row.get("enabled") else "strategy_enable"
        response = send(action, strategy=row["key"])
        print(f"\n{response.get('message', response)}\n")
        selected = []


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print()
        raise SystemExit(0)
