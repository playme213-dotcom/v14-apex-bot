#!/usr/bin/env python3
"""Resident live launcher and release watcher.

This is the first and only persistent Python process.  It keeps the bot
supervisor alive, periodically checks the remote updater version, downloads a
fresh one-shot ``updater.py`` when a release is available, runs it, deletes
the temporary runner, and restarts the bot.
"""
from __future__ import annotations

import ast
import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import json
import urllib.request
import base64
from pathlib import Path

from live.follower_onboarding import start_https_thread

PACKAGE_DIR = Path(__file__).resolve().parent
ROOT_DIR = PACKAGE_DIR.parent

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT_DIR / ".env", override=False)
except Exception:
    pass

BASE_URL = os.getenv("V14_UPDATE_BASE",
                     "https://raw.githubusercontent.com/playme213-dotcom/"
                     "v14-apex-bot/main/")
UPDATER_URL = BASE_URL + "live/updater.py"
GITHUB_API = os.getenv(
    "V14_GITHUB_API",
    "https://api.github.com/repos/playme213-dotcom/v14-apex-bot/contents/")
CHECK_INTERVAL_SECONDS = 60
TUI_SESSION = "v14bot"
LOG_DIR = Path(os.getenv("LOG_DIR", str(ROOT_DIR / "logs")))
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "start.log"

os.environ.setdefault("V14_LIVE_BUNDLE", "1")
for path in (ROOT_DIR, PACKAGE_DIR):
    value = str(path)
    if value not in sys.path:
        sys.path.insert(0, value)


def log(message: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] [START] {message}"
    print(line, flush=True)
    try:
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def parse_version(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", str(value)))


def file_hash(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def local_version() -> str:
    try:
        return (ROOT_DIR / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "v0.0.0"


def _github_contents(path: str) -> str:
    """Read a repository file through the Contents API.

    raw.githubusercontent.com can serve a stale edge cache for several minutes
    after a push. The API-backed contents endpoint follows the branch head, so
    use it first and retain the raw URL as a fallback.
    """
    url = GITHUB_API + path + "?ref=main"
    request = urllib.request.Request(url, headers={
        "User-Agent": "v14-updater",
        "Accept": "application/vnd.github+json",
    })
    with urllib.request.urlopen(request, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))
    content = payload.get("content", "")
    encoding = payload.get("encoding", "")
    if encoding == "base64":
        return base64.b64decode(content).decode("utf-8")
    return str(content)


def fetch_remote_updater() -> tuple[str, str]:
    errors = []
    text = ""
    try:
        text = _github_contents("live/updater.py")
    except Exception as exc:
        errors.append(f"contents API: {exc}")
    if not text:
        try:
            request = urllib.request.Request(
                UPDATER_URL, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(request, timeout=15) as response:
                text = response.read().decode("utf-8")
        except Exception as exc:
            errors.append(f"raw: {exc}")
    if not text:
        raise RuntimeError("; ".join(errors) or "updater download empty")
    match = re.search(r'^VERSION\s*=\s*["\']([^"\']+)["\']', text,
                      re.MULTILINE)
    if not match:
        raise ValueError("remote updater.py has no VERSION constant")
    return match.group(1).strip(), text


def embedded_manifest(source: str) -> dict[str, str]:
    """Read the remote updater's FILES map without executing it."""
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target = node.target.id
            value = node.value
        elif isinstance(node, ast.Assign):
            names = [item.id for item in node.targets
                     if isinstance(item, ast.Name)]
            if "FILES" not in names:
                continue
            target = "FILES"
            value = node.value
        else:
            continue
        if target != "FILES" or value is None:
            continue
        files = ast.literal_eval(value)
        if not isinstance(files, dict):
            raise ValueError("remote updater FILES is not a dict")
        manifest = {}
        for name, digest in files.items():
            if not isinstance(name, str) or not isinstance(digest, str):
                raise ValueError("remote updater FILES has invalid entries")
            relative = Path(name)
            if relative.is_absolute() or ".." in relative.parts:
                continue
            manifest[name] = digest
        return manifest
    raise ValueError("remote updater.py has no FILES manifest")


def drifted_files(manifest: dict[str, str]) -> list[str]:
    """Return deployable files that no longer match the remote release."""
    # updater.py is fetched and executed by this watcher on every check, so it
    # cannot carry a stable hash of itself. Never treat it as drift.
    return sorted(name for name, digest in manifest.items()
                  if name != "live/updater.py"
                  if file_hash(ROOT_DIR / name) != digest)


def restart_tui_board() -> None:
    """Restart the Textual Board tmux session after a TUI hot swap."""
    try:
        subprocess.run(["tmux", "kill-session", "-t", TUI_SESSION],
                       capture_output=True, timeout=10)
    except Exception:
        pass
    import time as _time
    _time.sleep(1)
    board = ROOT_DIR / "v14_board.py"
    if not board.is_file():
        return
    cmd = ["tmux", "new-session", "-d", "-s", TUI_SESSION,
           f"cd {ROOT_DIR} && exec {sys.executable} {board}"]
    try:
        subprocess.run(cmd, capture_output=True, timeout=15)
    except Exception as exc:
        log(f"TUI board restart failed: {exc}")


def stop_bot(process: subprocess.Popen | None, timeout: int = 25) -> None:
    if process is None or process.poll() is not None:
        return
    try:
        process.send_signal(signal.SIGINT)
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


def start_telegram() -> subprocess.Popen | None:
    """Start the Telegram bot as a supervised subprocess.

    Returns None when Telegram credentials are not configured, so the
    supervisor keeps running without it.
    """
    if not os.getenv("TELEGRAM_BOT_TOKEN") or not os.getenv("TELEGRAM_CHAT_ID"):
        log("Telegram bot disabled: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.")
        return None
    env = os.environ.copy()
    env["V14_UPDATER_MANAGED"] = "1"
    command = [sys.executable, "-m", "live.telegram_bot"]
    log("Starting Telegram bot supervisor")
    return subprocess.Popen(
        command, cwd=ROOT_DIR, env=env,
    )

def start_tui_board() -> None:
    """Start the Textual Board in a tmux session when the supervisor launches."""
    try:
        subprocess.run(["tmux", "kill-session", "-t", TUI_SESSION],
                       capture_output=True, timeout=10)
    except Exception:
        pass
    board = ROOT_DIR / "v14_board.py"
    if not board.is_file():
        log("TUI board not found; skipping tmux session")
        return
    cmd = ["tmux", "new-session", "-d", "-s", TUI_SESSION,
           f"cd {ROOT_DIR} && exec {sys.executable} {board}"]
    try:
        subprocess.run(cmd, capture_output=True, timeout=15)
        log(f"Started Textual Board tmux session {TUI_SESSION}")
    except Exception as exc:
        log(f"TUI board start failed: {exc}")

def start_bot() -> subprocess.Popen:
    env = os.environ.copy()
    env["V14_UPDATER_MANAGED"] = "1"
    command = [sys.executable, str(PACKAGE_DIR / "start_bot.py")]
    if not os.getenv("V14_ANSI_CONSOLE"):
        # The Textual Board owns the interactive terminal in the default
        # deployment. Keep this process as the headless engine supervisor.
        command.append("--supervisor-only")
        env["V14_HEADLESS"] = "1"
        log(f"Starting headless bot supervisor ({local_version()})")
    else:
        log(f"Starting ANSI bot supervisor ({local_version()})")
    return subprocess.Popen(
        command, cwd=ROOT_DIR, env=env,
    )


def run_one_shot_updater(source: str) -> int:
    """Write updater.py to a temporary path, run once, then always delete it."""
    handle, path = tempfile.mkstemp(prefix="v14-updater-", suffix=".py")
    os.close(handle)
    runner = Path(path)
    env = os.environ.copy()
    env["LOG_DIR"] = str(LOG_DIR)
    try:
        runner.write_text(source, encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(runner), "--target", str(ROOT_DIR),
             "--base-url", BASE_URL, "--quiet"],
            cwd=ROOT_DIR, env=env, timeout=300,
            stdout=subprocess.DEVNULL,
        ).returncode
    finally:
        runner.unlink(missing_ok=True)


def main() -> int:
    stop_requested = False

    def request_stop(signum, frame):
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    # Bootstrap a fresh copied bundle from the repository selection. Once the
    # bundle has its own selection, updates never overwrite operator choices.
    root_selection = ROOT_DIR / "strategy_pool" / "selection.json"
    bundle_selection = PACKAGE_DIR / "strategy_pool" / "selection.json"
    if root_selection.is_file() and not bundle_selection.exists():
        bundle_selection.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root_selection, bundle_selection)

    # Bring the Textual Board up once when the supervisor starts.
    start_tui_board()
    # Start the HTTPS server for remote top-up / monitor / credential intake
    # when TLS cert + origin are configured (bot on https).
    try:
        https_thread = start_https_thread()
        if https_thread:
            https_thread.start()
            log("HTTPS server started for follower setup / top-up / monitor")
    except Exception as exc:
        log(f"HTTPS server not started: {exc}")

    process: subprocess.Popen | None = None
    tg_process: subprocess.Popen | None = None
    last_check = 0.0
    while not stop_requested:
        now = time.time()
        if process is None or process.poll() is not None:
            if process is not None:
                log(f"Bot supervisor exited ({process.returncode}); restarting")
                time.sleep(5)
            process = start_bot()
        if tg_process is None or tg_process.poll() is not None:
            if tg_process is not None:
                log(f"Telegram bot exited ({tg_process.returncode}); restarting")
                time.sleep(2)
            tg_process = start_telegram()

        if now - last_check < CHECK_INTERVAL_SECONDS:
            time.sleep(1)
            continue
        last_check = now
        try:
            remote_version, source = fetch_remote_updater()
        except Exception as exc:
            log(f"Version check unavailable: {exc}")
            continue
        try:
            manifest = embedded_manifest(source)
        except Exception as exc:
            log(f"Remote manifest unavailable: {exc}; using version check")
            if parse_version(remote_version) <= parse_version(local_version()):
                continue
            drift: list[str] = []
        else:
            drift = drifted_files(manifest)
            version_ahead = parse_version(remote_version) > parse_version(
                local_version())
            if not version_ahead and not drift:
                continue

            if drift and not version_ahead:
                # Local files differ from the remote manifest but no new
                # version exists. Log it without restarting so the engine
                # keeps trading and the board stays connected.
                preview = ", ".join(drift[:4])
                if len(drift) > 4:
                    preview += f", +{len(drift) - 4} more"
                log(f"Local release drift (no restart): {preview}")
                last_check = time.time()
                continue

        if drift:
            preview = ", ".join(drift[:4])
            if len(drift) > 4:
                preview += f", +{len(drift) - 4} more"
            log(f"Local release drift: {preview}")
        else:
            log(f"New release {remote_version} > {local_version()}; applying patch")
        stop_bot(process)
        process = None
        start_hash = file_hash(Path(__file__))
        code = run_one_shot_updater(source)
        if code != 0:
            log(f"Updater exited with {code}; starting last verified release")
        elif file_hash(Path(__file__)) != start_hash:
            log("Launcher changed; reloading resident watcher")
            os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve())])
        # Restart the Textual Board when TUI files were swapped so the UI
        # picks up app.py / board.tcss changes without a manual restart.
        # ``drift`` is the set of files the one-shot updater refreshed.
        tui_swapped = code == 0 and any("live/tui/" in f for f in drift)
        if tui_swapped:
            log("TUI files changed; restarting Textual Board")
            restart_tui_board()
        # The temporary updater has been deleted by run_one_shot_updater.
        last_check = time.time()

    stop_bot(process)
    stop_bot(tg_process)
    try:
        subprocess.run(["tmux", "kill-session", "-t", TUI_SESSION],
                       capture_output=True, timeout=10)
    except Exception:
        pass
    log("Stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
