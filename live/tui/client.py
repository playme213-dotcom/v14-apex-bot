"""Read-only IPC client for the V14 Textual board."""
from __future__ import annotations

import json
import os
import socket
import time
from typing import Any

DEFAULT_SOCKET = "/tmp/v14_engine.sock"


def _request_once(action: str, sock_path: str, timeout: float,
                  payload: dict[str, Any]) -> dict:
    request_data = {"action": action, **payload}
    if not os.path.exists(sock_path):
        return {"status": "error", "message": f"engine socket not found: {sock_path}"}
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(timeout)
        client.connect(sock_path)
        client.sendall(json.dumps(request_data).encode("utf-8") + b"\n")
        chunks = []
        while not chunks or not chunks[-1].endswith(b"\n"):
            piece = client.recv(65536)
            if not piece:
                break
            chunks.append(piece)
        raw = b"".join(chunks).strip()
        return json.loads(raw.decode("utf-8")) if raw else {
            "status": "error", "message": "empty engine reply"}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}
    finally:
        client.close()


def request(action: str, sock_path: str = DEFAULT_SOCKET, timeout: float = 4.0,
            retries: int = 1, **payload: Any) -> dict:
    """Send one JSON line to the engine and read one JSON line back.

    A transient blip (engine briefly busy, socket not yet recreated) should
    not surface as "engine link lost", so retry once before giving up.
    """
    response = _request_once(action, sock_path, timeout, payload)
    for _ in range(max(0, retries)):
        if response.get("status") == "ok":
            break
        time.sleep(0.15)
        response = _request_once(action, sock_path, timeout, payload)
    return response


def snapshot(sock_path: str = DEFAULT_SOCKET) -> dict:
    """Fetch display-only state. Never raises for a UI refresh."""
    response = request("dashboard_snapshot", sock_path=sock_path)
    if response.get("status") != "ok":
        return {"status": "error", "message": response.get("message", str(response))}
    data = response.get("snapshot") or {}
    data["status"] = "ok"
    return data


def mode_request(mode: str, sock_path: str = DEFAULT_SOCKET,
                 api_key: str = "", api_secret: str = "",
                 timeout: float = 20.0,
                 allow_existing_exposure: bool = False) -> dict:
    """Ask the engine to switch modes. Credential checks can take a few seconds."""
    return request("set_mode", sock_path=sock_path, timeout=timeout, mode=mode,
                   api_key=api_key, api_secret=api_secret,
                   allow_existing_exposure=bool(allow_existing_exposure))
