#!/usr/bin/env python3
"""
V14 Multi-Slot CCXT Realtime Trading Engine - Persistent Launcher & Auto-Updater Daemon
-------------------------------------------------------------------------------------
- Secure credential retention in process memory across automatic updates
- Persistent runtime supervisor: restarts engine on unexpected termination
- Continuous Update Monitor (every 60s):
    * Checks local updates/ directory for staged versions (engine, supervisor, VERSION)
    * Queries remote Git repository or direct HTTP raw files for upstream updates
- Lossless Immediate Hot-Reload Even While Trading:
    * Flushes active position states & physical slots into bot_statistics.json
    * Gracefully stops running engine process
    * Synchronizes new engine and supervisor code
    * Seamlessly re-execs supervisor daemon via os.execv with credentials intact
    * Upgrades engine with active positions restored and trading resumed in under 2 seconds!
"""

import os
import sys
import time
import json
import signal
import subprocess
import getpass
import threading
import shutil

_BOOT_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_BOOT_SCRIPT_DIR, ".env"), override=False)
    if os.path.basename(_BOOT_SCRIPT_DIR) == "live":
        load_dotenv(os.path.join(os.path.dirname(_BOOT_SCRIPT_DIR), ".env"),
                    override=False)
except Exception:
    pass

# Configuration
CHECK_INTERVAL_SECONDS = 60
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
IS_LIVE_BUNDLE = os.path.basename(SCRIPT_DIR) == "live"
BASE_DIR = os.path.dirname(SCRIPT_DIR) if IS_LIVE_BUNDLE else SCRIPT_DIR
RELEASE_DIR = SCRIPT_DIR if IS_LIVE_BUNDLE else BASE_DIR
ENGINE_PATH = os.path.join(SCRIPT_DIR, "slot_engine.py")
BOARD_PATH = os.path.join(BASE_DIR, "v14_board.py")
UPDATES_DIR = os.path.join(BASE_DIR, "updates")
NEXTGEN_PATH = os.path.join(UPDATES_DIR, "slot_engine.py")
BASE_ENGINE_PATH = os.path.join(BASE_DIR, "for_improvement", "slot_engine.py")
STRATEGY_DIR = os.path.join(BASE_DIR, "strategies")
STATS_FILE = os.getenv("STATS_FILE", os.path.join(BASE_DIR, "bot_statistics.json"))
VERSION_FILE = (os.path.join(BASE_DIR, "VERSION") if os.path.isfile(os.path.join(BASE_DIR, "VERSION"))
                else os.path.join(RELEASE_DIR, "VERSION"))
LOG_DIR = os.getenv("LOG_DIR", os.path.join(BASE_DIR, "logs"))

os.makedirs(LOG_DIR, exist_ok=True)
DAEMON_LOG = os.path.join(LOG_DIR, "autoupdate_daemon.log")

LIVE_PACKAGE_FILES = (
    "__init__.py",
    "paths.py",
    "start.py",
    "start_bot.py",
    "version.md",
    "slot_engine.py",
    "strategy_api.py",
    "strategy_loader.py",
    "strategy_pool.py",
)

HTTP_RELEASE_FILES = [
    "VERSION",
    "start_bot.py",
    "slot_engine.py",
    "v14_board.py",
    "requirements-tui.txt",
    "for_improvement/slot_engine.py",
    "sim/feature_cache.py",
    "sim/replay_market.py",
    "sim/__init__.py",
    "live/MANIFEST.sha256",
    "strategy_pool/catalog.json",
    "strategy_pool/master.json",
    "pool/catalog.json",
]
for _name in LIVE_PACKAGE_FILES:
    HTTP_RELEASE_FILES.append(f"live/{_name}")

HTTP_RELEASE_OPTIONAL = [
    "strategy_pool/selection.json",
]


def _optional_remote_files(base_url: str, opener=None) -> list[str]:
    """Read live/MANIFEST.sha256 to discover nested bundle files."""
    from pathlib import PurePosixPath
    import re
    import urllib.request
    url = base_url + "live/MANIFEST.sha256"
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0"})
        fetch = opener or urllib.request.urlopen
        with fetch(request, timeout=10) as response:
            text = response.read().decode("utf-8")
    except Exception as exc:
        log_daemon(f"Could not read live manifest: {exc}")
        return []
    names = []
    for line in text.splitlines():
        match = re.match(r"^[0-9a-fA-F]{64}\s+\*?(.+)$", line.strip())
        if not match:
            continue
        name = match.group(1).strip().replace("\\", "/")
        if not name.startswith("live/") or name.endswith(("MANIFEST.sha256", ".pyc")):
            continue
        parts = PurePosixPath(name).parts
        if any(part in ("", ".", "..") for part in parts):
            continue
        names.append(name)
    return names

RELEASE_COPY_PATHS = (
    "VERSION",
    "start_bot.py",
    "slot_engine.py",
    "v14_board.py",
    "requirements-tui.txt",
    "for_improvement/slot_engine.py",
    "sim/feature_cache.py",
    "sim/replay_market.py",
    "sim/__init__.py",
    "strategy_pool",
    "pool/catalog.json",
)

PRESERVED_RELEASE_FILES = (
    "strategy_pool/selection.json",
    "live/strategy_pool/selection.json",
    "live/strategy_pool/governor_config.json",
)

LIVE_RUNTIME_NAMES = {
    ".env",
    "bot_statistics.json",
    "stats.json",
}
LIVE_RUNTIME_DIRS = {
    "__pycache__",
    "cache",
    "logs",
    "state",
}
LIVE_RUNTIME_SUFFIXES = (".pyc", ".pyo", ".log")


def _skip_live_runtime(relative: str, name: str) -> bool:
    """Never deploy credentials, runtime state, logs, or bytecode from live/."""
    parts = relative.replace("\\", "/").split("/")
    if any(part in LIVE_RUNTIME_DIRS for part in parts):
        return True
    if name in LIVE_RUNTIME_NAMES or name.startswith(".env."):
        return True
    return name.endswith(LIVE_RUNTIME_SUFFIXES)


def _sync_release_files(source_root: str, target_base: str) -> list[str]:
    """Copy root release files and the complete live bundle for an update."""
    copied = []
    preserved = {}
    for name in PRESERVED_RELEASE_FILES:
        path = os.path.join(target_base, name)
        if os.path.isfile(path):
            preserved[name] = open(path, "rb").read()
    for name in RELEASE_COPY_PATHS:
        source = os.path.join(source_root, name)
        target = os.path.join(target_base, name)
        if not os.path.exists(source):
            continue
        if os.path.isdir(source):
            if os.path.abspath(source) == os.path.abspath(target):
                continue
            shutil.copytree(source, target, dirs_exist_ok=True)
            copied.append(name)
            continue
        if os.path.abspath(source) == os.path.abspath(target):
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy2(source, target)
        copied.append(name)
    copied.extend(f"live/{name}" for name in _sync_live_package(source_root, target_base))
    for name, payload in preserved.items():
        path = os.path.join(target_base, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(payload)
    return copied


def _sync_live_package(source_root: str, target_base: str) -> list[str]:
    """Copy the complete live package, including nested data folders."""
    source_dir = os.path.join(source_root, "live")
    target_dir = os.path.join(target_base, "live")
    if not os.path.isdir(source_dir):
        return []
    os.makedirs(target_dir, exist_ok=True)
    copied = []
    for current, dirs, files in os.walk(source_dir):
        dirs[:] = sorted(d for d in dirs if d not in LIVE_RUNTIME_DIRS)
        relative = os.path.relpath(current, source_dir)
        destination = target_dir if relative == "." else os.path.join(target_dir, relative)
        os.makedirs(destination, exist_ok=True)
        for name in sorted(files):
            if _skip_live_runtime(relative, name):
                continue
            source = os.path.join(current, name)
            target = os.path.join(destination, name)
            if os.path.abspath(source) == os.path.abspath(target):
                continue
            shutil.copy2(source, target)
            copied.append(os.path.relpath(target, target_dir).replace(os.sep, "/"))
    return copied


def log_daemon(msg: str):
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    formatted = f"[{ts}] [AUTO-UPDATER] {msg}"
    print(formatted, flush=True)
    try:
        with open(DAEMON_LOG, "a") as f:
            f.write(formatted + "\n")
    except Exception:
        pass


def get_current_version() -> str:
    if os.path.exists(VERSION_FILE):
        try:
            with open(VERSION_FILE, "r") as f:
                return f.read().strip()
        except Exception:
            pass
    return "v14.2.0"


def parse_ver(v_str: str) -> tuple:
    try:
        clean = v_str.lstrip("v").strip()
        parts = clean.split(".")
        return tuple(int(x) for x in parts if x.isdigit())
    except Exception:
        return (0, 0, 0)


def read_active_positions_count() -> int:
    """Reads active positions count from the persistent statistics file written by the engine."""
    if os.path.exists(STATS_FILE):
        try:
            with open(STATS_FILE, "r") as f:
                data = json.load(f)
            return int(data.get("active_slots_count", 0))
        except Exception:
            pass
    return 0


def _strategy_pool_module():
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    from live import strategy_pool
    return strategy_pool


def _strategy_meta(key: str):
    """Load exit geometry from the installed/pool plugin without importing it twice."""
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    from live.strategy_loader import discover_strategies
    for folder in (os.path.join(BASE_DIR, "strategies"),
                   os.path.join(BASE_DIR, "live", "strategies"),
                   os.path.join(BASE_DIR, "pool", "strategies"),
                   os.path.join(BASE_DIR, "pool", "candidates")):
        path = folder
        if not os.path.isdir(path):
            continue
        try:
            strategy = discover_strategies(path).get(key)
        except Exception:
            strategy = None
        if strategy is not None:
            return strategy.META
    return None


def _strategy_detail(key: str, entry: dict) -> str:
    meta = _strategy_meta(key)
    pool = _strategy_pool_module()
    metrics = pool.catalog_metrics(entry, meta)
    parts = [f"WR={pool.format_optional(metrics['win_rate'], '.1f', '%')}",
             f"DD={pool.format_optional(metrics['drawdown'], '.2f', '%')}",
             f"Freq={metrics['annual_trades'] if metrics.get('annual_trades') is not None else 'n/a'}",
             f"R={pool.format_reward(metrics['tp1_r'], metrics['tp2_r'])}"]
    extra = pool.format_metrics_extra(metrics)
    if extra:
        parts.append(extra)
    return " ".join(parts)


_PENDING_KEY = ""


_TTY_STATE = {"fd": None, "attrs": None}


def _enter_cbreak() -> None:
    """Keep the terminal in cbreak mode for the whole menu session.

    Restoring termios between keypresses flushes typeahead, which silently
    drops the second digit of inputs like ``12``.
    """
    if _TTY_STATE["fd"] is not None or not sys.stdin.isatty():
        return
    import termios
    import tty
    fd = sys.stdin.fileno()
    attrs = termios.tcgetattr(fd)
    tty.setcbreak(fd)
    _TTY_STATE["fd"] = fd
    _TTY_STATE["attrs"] = attrs


def _exit_cbreak() -> None:
    if _TTY_STATE["fd"] is None:
        return
    try:
        import termios
        termios.tcsetattr(_TTY_STATE["fd"], termios.TCSADRAIN, _TTY_STATE["attrs"])
    except Exception:
        pass
    _TTY_STATE["fd"] = None
    _TTY_STATE["attrs"] = None


def read_single_key() -> str:
    """Read one keypress without requiring Enter."""
    global _PENDING_KEY
    if _PENDING_KEY:
        ch, _PENDING_KEY = _PENDING_KEY, ""
        return ch
    if not sys.stdin.isatty():
        try:
            return sys.stdin.readline().strip().lower()
        except Exception:
            return ""
    if os.name == "nt":
        import msvcrt
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            msvcrt.getwch()
            return ""
        return ch.lower()
    _enter_cbreak()
    raw = os.read(sys.stdin.fileno(), 1)
    if not raw:
        return ""
    ch = raw.decode("utf-8", errors="ignore")
    if ch == "\x1b":
        return "q"
    return ch.lower()


def key_ready(timeout: float = 0.35) -> bool:
    """True when another byte is waiting on stdin within ``timeout``."""
    if not sys.stdin.isatty():
        return False
    try:
        import select
        ready, _, _ = select.select([sys.stdin.fileno()], [], [], max(0.0, timeout))
        return bool(ready)
    except Exception:
        return False


def read_row_number(first: str = "", max_wait: float = 0.4,
                    max_digits: int = 2) -> str:
    """Read a row number, waiting briefly for a second digit.

    ``first`` is a digit the caller already consumed; without it the loop
    would drop the first key and read the next one as the row.
    """
    if not sys.stdin.isatty():
        return (first or sys.stdin.readline().strip().lower())
    if not first:
        first = read_single_key()
    if not first.isdigit() or first == "0" or max_digits < 2:
        return first
    if not key_ready(max_wait):
        return first
    second = read_single_key()
    if second.isdigit():
        return first + second
    global _PENDING_KEY
    _PENDING_KEY = second
    return first


def _strategy_rows(sort_key: str = "") -> list[dict]:
    """Catalog rows annotated with selected/active state for the toggle menu."""
    pool = _strategy_pool_module()
    catalog = pool.load_catalog(pool.master_catalog_path())
    installed = set(pool.installed_keys())
    selected = set(pool.load_selection())
    # An empty selection means "all installed" UNLESS the user explicitly
    # disabled everything; otherwise V would instantly look like enable-all.
    all_off = pool.selection_is_all_off()
    rows = []
    for entry in pool.sort_catalog(catalog["strategies"], sort_key, _strategy_meta):
        key = entry["key"]
        rows.append({
            "key": key,
            "entry": entry,
            "active": key in installed,
            "enabled": (not all_off
                        and (key in selected or (not selected and key in installed))),
            "detail": pool.catalog_metrics(entry, _strategy_meta(key)),
        })
    return rows


C_RESET = "\033[0m"
C_BOLD = "\033[1m"
C_DIM = "\033[2m"
C_GREEN = "\033[32m"
C_YELLOW = "\033[33m"
C_RED = "\033[31m"
C_CYAN = "\033[36m"
C_MAGENTA = "\033[35m"


def _color_enabled() -> bool:
    return (sys.stdout.isatty()
            and not os.getenv("NO_COLOR")
            and os.getenv("TERM", "") != "dumb")


def _paint(text: str, color: str) -> str:
    """Colorize text without changing its visible width."""
    return f"{color}{text}{C_RESET}" if _color_enabled() else text


def _color_by(value, good, warn, *, invert: bool = False) -> str:
    """Pick a color from thresholds; ``invert`` is for lower-is-better metrics."""
    if value is None:
        return C_DIM
    if invert:
        if value <= good:
            return C_GREEN
        return C_YELLOW if value <= warn else C_RED
    if value >= good:
        return C_GREEN
    return C_YELLOW if value >= warn else C_RED


def render_strategy_menu(sort_key: str = "") -> None:
    """Compact strategy manager mirroring the live slot engine's [G] menu."""
    pool = _strategy_pool_module()
    rows = _strategy_rows(sort_key)
    enabled = sum(1 for row in rows if row["enabled"])
    label = pool.CATALOG_SORTS.get(sort_key, "default")
    print("\033[2J\033[H", end="")
    print("=" * 96)
    print(f" {C_BOLD}STRATEGY MANAGEMENT (LAUNCH POOL){C_RESET}" if _color_enabled()
          else " STRATEGY MANAGEMENT (LAUNCH POOL)")
    count_col = C_GREEN if enabled else C_RED
    print(f" Enabled: {_paint(f'{enabled}/{len(rows)}', count_col)} | Sort: {label}")
    print(f" {C_CYAN}[S]{C_RESET} Win rate  {C_CYAN}[L]{C_RESET} Drawdown  "
          f"{C_CYAN}[T]{C_RESET} Reward/Risk  {C_CYAN}[W]{C_RESET} Reset sort  "
          f"{C_CYAN}[F]{C_RESET} Sync  {C_CYAN}[Q]{C_RESET} Back")
    print("-" * 96)
    for index, row in enumerate(rows, 1):
        entry = row["entry"]
        # Pad before coloring so escape codes never shift the columns.
        state_text = "ON " if row["enabled"] else "OFF"
        state = _paint(state_text, f"{C_BOLD}{C_GREEN}" if row["enabled"] else f"{C_DIM}{C_RED}")
        name = str(entry.get("name", ""))[:24]
        detail = row["detail"]
        reward = pool.format_reward(detail.get("tp1_r"), detail.get("tp2_r"))
        wr = pool.format_optional(detail.get("win_rate"), ".1f", "%")
        dd = pool.format_optional(detail.get("drawdown"), ".1f", "%")
        annual_trades = detail.get("annual_trades")
        freq = "n/a" if annual_trades is None else str(int(annual_trades))
        wr_col = _color_by(detail.get("win_rate"), 70.0, 55.0)
        dd_col = _color_by(detail.get("drawdown"), 5.0, 15.0, invert=True)
        rr_val = detail.get("tp2_r")
        rr_col = _color_by(float(rr_val) if rr_val is not None else None, 3.0, 2.0)
        print(f" [{index:2d}] {state} {row['key']:<20} {str(entry.get('tier_label', '?')):>2} "
              f"WR={_paint(f'{wr:>5}', wr_col)} DD={_paint(f'{dd:>5}', dd_col)} "
              f"Freq={freq:>4} "
              f"R={_paint(f'{reward:<9}', rr_col)} {name}")
    print("-" * 96)
    print(f" Number: toggle ON/OFF (no Enter) | {C_CYAN}E{C_RESET}: enable all | "
          f"{C_CYAN}V{C_RESET}: disable all | {C_CYAN}A{C_RESET}: add file | "
          f"{C_CYAN}X{C_RESET}: remove file | {C_CYAN}Q{C_RESET}: back")
    print("=" * 96)


def _selection_baseline(pool) -> set[str]:
    """Current pool to toggle against, never silently shrinking it.

    selection.json wins. When it is empty, fall back to the already-installed
    plugins and then to the full catalog, so toggling one strategy off cannot
    discard the rest of the configured pool.
    """
    chosen = set(pool.load_selection())
    if chosen or pool.selection_is_all_off():
        return chosen
    chosen = set(pool.installed_keys())
    if chosen:
        return chosen
    catalog = pool.load_catalog(pool.master_catalog_path())
    return {entry["key"] for entry in catalog.get("strategies", [])}


def _apply_toggle(key: str, enable: bool) -> None:
    pool = _strategy_pool_module()
    all_off = pool.selection_is_all_off()
    chosen = set() if all_off else _selection_baseline(pool)
    if enable:
        error = pool.limit_error(len(chosen), 0 if key in chosen else 1)
        if error:
            print(f"⛔ {error}", flush=True)
            return
        try:
            pool.install_strategy(key, force=False)
        except Exception as exc:
            print(f"Could not install {key}: {exc}")
            return
        chosen.add(key)
    else:
        chosen.discard(key)
    if not chosen:
        # Turning the last one off keeps an explicit all-off state so the
        # engine does not fall back to running everything.
        try:
            pool.save_selection([], all_off=True)
        except Exception as exc:
            print(f"Could not apply selection: {exc}")
            return
        print(f"⚙️  {key} -> DISABLED (all strategies now off)", flush=True)
        return
    try:
        if enable:
            pool.activate_selection(chosen, remove_unselected=False)
        else:
            # Keep the remaining files installed so re-enabling later is instant
            # and a hot update does not lose the rest of the pool.
            pool.install_strategy(key, force=False)
            pool.save_selection(chosen)
    except Exception as exc:
        print(f"Could not apply selection: {exc}")
        return
    state = "ENABLED" if enable else "DISABLED"
    print(f"⚙️  {key} -> {state}", flush=True)


def toggle_strategy_by_number(rows: list[dict], number: int) -> None:
    if not 1 <= number <= len(rows):
        print(f"No row {number}; choose 1-{len(rows)}")
        return
    row = rows[number - 1]
    _apply_toggle(row["key"], not row["enabled"])


def set_all_strategies(enabled: bool) -> None:
    """Enable every catalog strategy, or persist an explicit all-off state."""
    pool = _strategy_pool_module()
    if not enabled:
        try:
            pool.save_selection([], all_off=True)
        except Exception as exc:
            print(f"Could not disable strategies: {exc}")
            return
        print("⚙️  All strategies DISABLED (launch will ask you to enable one).")
        return
    keys = [row["key"] for row in _strategy_rows("")]
    if not keys:
        print("Catalog is empty; sync the master pool first.")
        return
    if len(keys) > pool.MAX_ENABLED_STRATEGIES:
        print(f"⛔ Enable all is blocked: {len(keys)} installed strategies would "
              f"exceed the {pool.MAX_ENABLED_STRATEGIES}-strategy limit.",
              flush=True)
        return
    try:
        pool.activate_selection(keys, remove_unselected=False)
    except Exception as exc:
        print(f"Could not update strategies: {exc}")
        return
    print(f"⚙️  All {len(keys)} strategies ENABLED")


def _pause(message: str = "Press any key to continue...") -> None:
    print(message, flush=True)
    try:
        read_single_key()
    except Exception:
        pass


def sync_master_pool() -> None:
    """Download the master catalog and every strategy file into pool/."""
    pool = _strategy_pool_module()
    print("Syncing master pool (catalog + all strategy files)...", flush=True)
    try:
        result = pool.sync_master_pool(download_strategies=True)
    except Exception as exc:
        print(f"❌ Master pool sync failed: {exc}")
        _pause()
        return
    print(f"✅ Master catalog: {result['catalog']} strategies", flush=True)
    print(f"✅ Downloaded to pool/: {len(result['downloaded'])}", flush=True)
    if result["errors"]:
        print(f"⚠️  {len(result['errors'])} downloads failed:")
        for error in result["errors"][:10]:
            print(f"   - {error}")
    else:
        print("All strategy files are up to date.")
    _pause()


def add_strategy(sort_key: str = "") -> None:
    """List the full catalog and enable a chosen strategy.

    "Add file" copies the strategy plugin into strategies/ and turns it on;
    it is the same as pressing that row's number, but lets you browse them.
    """
    pool = _strategy_pool_module()
    rows = _strategy_rows(sort_key)
    if not rows:
        print("Catalog is empty; sync the master pool first.")
        return
    print("Full catalog (active = file already in strategies/):")
    print(f" {'#':>3}  {'STATE':<4} {'FILE':<4} {'KEY':<20} NAME")
    for index, row in enumerate(rows, 1):
        state = "ON  " if row["enabled"] else ("file" if row["active"] else "off ")
        print(f" [{index:2d}] {state:<4} {'yes' if row['active'] else 'no':<4} "
              f"{row['key']:<20} {str(row['entry'].get('name', ''))[:30]}")
    raw = input("Number to add/enable (blank cancels): ").strip()
    if not raw.isdigit() or not 1 <= int(raw) <= len(rows):
        return
    _apply_toggle(rows[int(raw) - 1]["key"], True)


def remove_strategy() -> None:
    pool = _strategy_pool_module()
    installed = pool.installed_keys()
    if not installed:
        print("No strategies are installed.")
        return
    for index, key in enumerate(installed, 1):
        print(f" [{index:2d}] {key}")
    raw = input("Number to remove (blank cancels): ").strip()
    if not raw.isdigit() or not 1 <= int(raw) <= len(installed):
        return
    key = installed[int(raw) - 1]
    confirm = input(f"Remove {key}? type REMOVE: ").strip()
    if confirm != "REMOVE":
        print("Removal cancelled.")
        return
    path = pool.remove_strategy(key)
    print(f"Removed {key} ({path})" if path else f"Could not remove {key}")


def manage_strategy_pool() -> list[str]:
    """Single-key strategy manager: press a row number to toggle instantly."""
    pool = _strategy_pool_module()
    sort_key = ""
    if not pool.load_selection():
        try:
            auto = pool.ensure_selection()
            if auto:
                print(f"No strategy saved; auto-selected top {len(auto)}: {', '.join(auto)}")
        except Exception as exc:
            print(f"Could not auto-select top strategies: {exc}")
    sort_inputs = {"s": "w", "l": "d", "t": "r"}
    # Enter cbreak before the first render: input typed while the menu is
    # drawing must not be line-buffered or the first digit is lost.
    _enter_cbreak()
    try:
        return _strategy_menu_loop(pool, sort_key, sort_inputs)
    finally:
        _exit_cbreak()


def _strategy_menu_loop(pool, sort_key: str, sort_inputs: dict) -> list[str]:
    # Flush typeahead left over from launch before drawing the first menu.
    if sys.stdin.isatty():
        try:
            import termios
            termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
        except Exception:
            pass
    while True:
        render_strategy_menu(sort_key)
        action = read_single_key()
        if action.isdigit():
            action = read_row_number(action) if len(action) == 1 else action
            if action.isdigit():
                toggle_strategy_by_number(_strategy_rows(sort_key), int(action))
            continue
        if action in sort_inputs:
            sort_key = sort_inputs[action]
        elif action == "w":
            sort_key = ""
        elif action == "e":
            set_all_strategies(True)
        elif action == "v":
            set_all_strategies(False)
        elif action == "a":
            add_strategy(sort_key)
        elif action == "x":
            remove_strategy()
        elif action == "f":
            sync_master_pool()
        elif action in ("q", "b", ""):
            break
    return pool.load_selection()


def prepare_strategy_launch() -> bool:
    """Validate the selected pool before the engine starts."""
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    from live import strategy_pool
    if strategy_pool.selection_is_all_off():
        installed = set(strategy_pool.installed_keys())
        if "PRICE_REACTION" not in installed:
            print("\nCannot start slot engine: all strategies are disabled.")
            print("Open [1] Manage strategies and enable at least one.")
            return False
        os.environ["ENABLED_STRATEGIES"] = "PRICE_REACTION"
        print("\nSelected strategies: PRICE_REACTION")
        print("Normal strategy pool is OFF; the fixed-trust signal stays active.")
        return True
    selected = strategy_pool.load_selection()
    # A selection can drift from strategies/ after a manual remove, a partial
    # sync, or a fresh checkout. Restore missing picks from the master pool so
    # the strategies chosen in start_bot are the ones that actually run.
    installed = set(strategy_pool.installed_keys())
    shadow_only = set(strategy_pool.load_shadow_only())
    missing = [key for key in (selected or []) if key not in installed]
    if missing:
        catalog = strategy_pool.load_catalog(
            strategy_pool.master_catalog_path()).get("_by_key", {})
        installable = [
            key for key in missing
            if key in catalog and key not in shadow_only
        ]
        for key in installable:
            try:
                strategy_pool.install_strategy(key, force=True)
                print("Restored selected strategy:", key)
            except Exception as exc:
                print(f"Could not restore selected strategy {key}: {exc}")
    if selected:
        selected, dropped = strategy_pool.sanitize_selection(selected)
        if dropped:
            print("Ignored unavailable/stale selected strategies:",
                  ", ".join(dropped))
    ok, keys, errors = strategy_pool.validate_selection(selected or None)
    if not ok:
        print("\nCannot start slot engine:")
        for error in errors:
            print(f"  - {error}")
        return False
    if not keys:
        print("\nCannot start slot engine: no installed and selected strategies.")
        return False
    os.environ["ENABLED_STRATEGIES"] = ",".join(keys)
    print("\nSelected strategies:", ", ".join(keys))
    print("Strategy folder check: PASSED")
    return True


class BotSupervisor:
    def __init__(self, dry_run: bool, api_key: str, api_secret: str):
        self.dry_run = dry_run
        self.api_key = api_key
        self.api_secret = api_secret
        self.process: subprocess.Popen = None
        self.stop_requested = False
        self.current_version = get_current_version()
        
        # Persist across supervisor re-execs in os.environ
        os.environ["DRY_RUN"] = "false" if not dry_run else "true"
        os.environ["LEVERAGE"] = "5"
        os.environ["STATS_FILE"] = STATS_FILE
        if not dry_run and api_key and api_secret:
            os.environ["GATE_API_KEY"] = api_key
            os.environ["GATE_API_SECRET"] = api_secret
            
        if "ENABLED_STRATEGIES" not in os.environ:
            from live import strategy_pool
            selected = strategy_pool.load_selection()
            if selected:
                os.environ["ENABLED_STRATEGIES"] = ",".join(selected)
        self.env = os.environ.copy()

    def start_engine_process(self):
        """Starts the trading engine as a child subprocess."""
        cmd = [sys.executable, ENGINE_PATH]
        log_daemon(f"Starting engine process ({self.current_version}): {' '.join(cmd)}")
        engine_env = self.env.copy()
        # When an external Board owns the terminal, the engine must keep the
        # socket and dashboard snapshot live without repainting ANSI frames.
        engine_env.setdefault("V14_HEADLESS", "1")
        self.process = subprocess.Popen(
            cmd,
            env=engine_env,
            cwd=BASE_DIR
        )

    def stop_engine_process(self, timeout: int = 15):
        """Gracefully stops the running engine process."""
        if self.process and self.process.poll() is None:
            log_daemon(f"Sending SIGINT (KeyboardInterrupt) to engine PID {self.process.pid} for graceful shutdown...")
            try:
                self.process.send_signal(signal.SIGINT)
                self.process.wait(timeout=timeout)
                log_daemon("Engine process exited cleanly.")
            except subprocess.TimeoutExpired:
                log_daemon(f"Engine did not terminate within {timeout}s, sending SIGTERM...")
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    log_daemon("Engine process forcefully killed.")

    def check_for_updates(self) -> tuple[bool, str]:
        """
        Checks for available updates:
        1. Local updates/slot_engine.py having newer timestamp or differing content
        2. Git remote repository having new commits or updated VERSION
        Returns (has_update: bool, source_description: str)
        """
        # 1. Check if start_bot.py has an update staged in updates/
        staged_start_bot = os.path.join(UPDATES_DIR, "start_bot.py")
        if os.path.exists(staged_start_bot):
            try:
                with open(__file__, "r") as f1, open(staged_start_bot, "r") as f2:
                    if f1.read() != f2.read():
                        return True, "Local Staged Supervisor (updates/start_bot.py)"
            except Exception as e:
                log_daemon(f"Error checking staged start_bot: {e}")

        # 2. Check local staged engine updates
        if os.path.exists(NEXTGEN_PATH):
            try:
                with open(BASE_ENGINE_PATH, "r") as f1, open(NEXTGEN_PATH, "r") as f2:
                    if f1.read() != f2.read():
                        return True, "Local Staged Engine (updates/slot_engine.py)"
            except Exception as e:
                log_daemon(f"Error checking local update diff: {e}")

        # Check if VERSION on disk is newer than currently running version in memory
        disk_ver = get_current_version()
        if parse_ver(disk_ver) > parse_ver(self.current_version):
            return True, f"Disk Version ({disk_ver} > {self.current_version})"

        # 3. Check local staged VERSION file
        staged_version = os.path.join(UPDATES_DIR, "VERSION")
        if os.path.exists(staged_version):
            try:
                with open(staged_version, "r") as f2:
                    v_staged = f2.read().strip()
                    if parse_ver(v_staged) > parse_ver(self.current_version):
                        return True, f"Local Staged Version ({v_staged} > {self.current_version})"
            except Exception as e:
                log_daemon(f"Error checking staged VERSION: {e}")

        # 2. Check Git repository updates
        git_dir = os.path.join(BASE_DIR, ".git")
        if not os.path.exists(git_dir):
            parent_git = os.path.join(os.path.dirname(BASE_DIR), "v14-apex-bot", ".git")
            if os.path.exists(parent_git):
                git_dir = parent_git

        if os.path.exists(git_dir):
            repo_path = os.path.dirname(git_dir)
            try:
                # Fetch remote silently
                fetch_cmd = ["git", "-C", repo_path, "fetch", "origin", "main"]
                res = subprocess.run(fetch_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
                if res.returncode == 0:
                    status_cmd = ["git", "-C", repo_path, "rev-list", "HEAD..origin/main", "--count"]
                    count_res = subprocess.run(status_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
                    commits_behind = int(count_res.stdout.strip() or 0)
                    if commits_behind > 0:
                        return True, f"GitHub Remote ({commits_behind} new commit(s) on origin/main)"
            except Exception:
                pass
        else:
            # Fallback 3: No local .git folder? Query GitHub raw VERSION file over HTTP via urllib!
            try:
                import urllib.request
                url = "https://raw.githubusercontent.com/playme213-dotcom/v14-apex-bot/main/VERSION"
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    remote_ver = resp.read().decode("utf-8").strip()
                if remote_ver and parse_ver(remote_ver) > parse_ver(self.current_version):
                    return True, f"GitHub Direct HTTP ({remote_ver} > {self.current_version})"
            except Exception:
                pass

        return False, ""

    def apply_update(self, update_source: str):
        """Applies the detected update to the engine file."""
        log_daemon(f"🚀 Applying update from: {update_source}...")
        
        # If Git update, pull latest code
        git_dir = os.path.join(BASE_DIR, ".git")
        if not os.path.exists(git_dir):
            parent_git = os.path.join(os.path.dirname(BASE_DIR), "v14-apex-bot", ".git")
            if os.path.exists(parent_git):
                git_dir = parent_git

        if "GitHub" in update_source and os.path.exists(git_dir):
            repo_path = os.path.dirname(git_dir)
            try:
                subprocess.run(["git", "-C", repo_path, "pull", "origin", "main"], check=True, timeout=30)
                copied = _sync_release_files(repo_path, BASE_DIR)
                if copied:
                    log_daemon(f"Live package synchronized: {', '.join(copied)}")
                log_daemon("Git pull and file synchronization complete!")
            except Exception as e:
                log_daemon(f"Error during git pull: {e}")
        elif "GitHub Direct HTTP" in update_source or ("GitHub" in update_source and not os.path.exists(git_dir)):
            # Direct HTTP Download Fallback (No git binary required!)
            import urllib.request
            base_url = "https://raw.githubusercontent.com/playme213-dotcom/v14-apex-bot/main/"
            preserved = {}
            for name in PRESERVED_RELEASE_FILES:
                path = os.path.join(BASE_DIR, name)
                if os.path.isfile(path):
                    with open(path, "rb") as handle:
                        preserved[name] = handle.read()
            bundle_files = _optional_remote_files(base_url)
            for fname in list(dict.fromkeys(
                    HTTP_RELEASE_FILES + HTTP_RELEASE_OPTIONAL + bundle_files)):
                if fname in PRESERVED_RELEASE_FILES:
                    continue
                try:
                    f_url = base_url + fname
                    req = urllib.request.Request(f_url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        content = resp.read()
                    target = os.path.join(BASE_DIR, fname)
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with open(target, "wb") as f_out:
                        f_out.write(content)
                    log_daemon(f"📥 Successfully downloaded {fname} via direct HTTP!")
                except Exception as e:
                    log_daemon(f"Failed to download {fname} via HTTP: {e}")
            for name, payload in preserved.items():
                path = os.path.join(BASE_DIR, name)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as handle:
                    handle.write(payload)

        # If local nextgen file differs, copy it over
        if os.path.exists(NEXTGEN_PATH):
            try:
                os.makedirs(os.path.dirname(BASE_ENGINE_PATH), exist_ok=True)
                with open(NEXTGEN_PATH, "r") as f_src, open(BASE_ENGINE_PATH, "w") as f_dst:
                    f_dst.write(f_src.read())
                log_daemon(f"Copied {NEXTGEN_PATH} -> {BASE_ENGINE_PATH}")
            except Exception as e:
                log_daemon(f"Error copying nextgen engine: {e}")

        # A staged release may include changes to the live API, loader, or
        # catalog renderer. Copy the whole package, not only the engine.
        copied = _sync_release_files(UPDATES_DIR, BASE_DIR)
        if copied:
            log_daemon(f"Staged release files synchronized: {', '.join(copied)}")

        # Check if local staged start_bot was provided
        staged_start_bot = os.path.join(UPDATES_DIR, "start_bot.py")
        if os.path.exists(staged_start_bot):
            supervisor_targets = {os.path.join(BASE_DIR, "start_bot.py")}
            live_target = os.path.join(BASE_DIR, "live", "start_bot.py")
            if os.path.isdir(os.path.dirname(live_target)):
                supervisor_targets.add(live_target)
            for target in sorted(supervisor_targets):
                try:
                    with open(staged_start_bot, "r") as src, open(target, "w") as dst:
                        dst.write(src.read())
                    log_daemon(f"Updated supervisor: {target}")
                except Exception as e:
                    log_daemon(f"Error copying staged start_bot to {target}: {e}")

        # Check if local staged VERSION was provided
        staged_version = os.path.join(UPDATES_DIR, "VERSION")
        if os.path.exists(staged_version):
            version_targets = {VERSION_FILE}
            live_version = os.path.join(BASE_DIR, "live", "VERSION")
            if os.path.isdir(os.path.dirname(live_version)):
                version_targets.add(live_version)
            for target in sorted(version_targets):
                try:
                    with open(staged_version, "r") as src, open(target, "w") as dst:
                        dst.write(src.read())
                    log_daemon(f"Updated version file: {target}")
                except Exception as e:
                    log_daemon(f"Error copying staged VERSION to {target}: {e}")

        self.current_version = get_current_version()
        log_daemon(f"Update applied successfully! Current Version is now: {self.current_version}")

    def run(self):
        """Supervisor main event loop."""
        self.start_engine_process()
        last_update_check = time.time()
        pending_update = None

        while not self.stop_requested:
            try:
                time.sleep(2)
                now = time.time()

                # Check if engine process died unexpectedly
                if self.process.poll() is not None:
                    exit_code = self.process.returncode
                    log_daemon(f"⚠️ Engine process exited with code {exit_code}. Restarting in 5 seconds...")
                    time.sleep(5)
                    self.start_engine_process()
                    continue

                # Periodic update checking
                if now - last_update_check >= CHECK_INTERVAL_SECONDS:
                    last_update_check = now
                    has_update, source = self.check_for_updates()
                    status_file = os.path.join(LOG_DIR, "pending_update.txt")
                    if has_update:
                        pending_update = source
                        # Dynamically determine target version from staged file, remote source, or GitHub HTTP
                        target_ver = ""
                        for p in [os.path.join(UPDATES_DIR, "VERSION"), os.path.join(BASE_DIR, "VERSION")]:
                            if os.path.exists(p):
                                try:
                                    with open(p) as vf:
                                        target_ver = vf.read().strip()
                                        if target_ver and target_ver != self.current_version:
                                            break
                                except Exception:
                                    pass
                        if not target_ver or target_ver == self.current_version:
                            try:
                                import urllib.request
                                url = "https://raw.githubusercontent.com/playme213-dotcom/v14-apex-bot/main/VERSION"
                                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                                with urllib.request.urlopen(req, timeout=5) as r:
                                    target_ver = r.read().decode("utf-8").strip()
                            except Exception:
                                pass
                        if not target_ver:
                            target_ver = "New Version"
                        
                        log_daemon(f"🔔 UPDATE DETECTED from {source} -> Target: {target_ver}!")
                        if target_ver != self.current_version:
                            try:
                                with open(status_file, "w") as sf:
                                    sf.write(target_ver)
                            except Exception:
                                pass
                    else:
                        pending_update = None
                        if os.path.exists(status_file):
                            try:
                                os.remove(status_file)
                            except Exception:
                                pass

                # If an update is pending, perform immediate lossless hot-reload
                if pending_update:
                    active_positions = read_active_positions_count()
                    log_daemon(f"🚀 [LOSSLESS HOT-RELOAD] Update from {pending_update} detected! Active Slots: [{active_positions} / 10]. Performing hot-reload...")
                    # 1. Stop engine cleanly (engine flushes active slots to bot_statistics.json)
                    self.stop_engine_process()
                    # 2. Apply updates from source
                    self.apply_update(pending_update)
                    pending_update = None
                    # 3. Seamlessly re-exec supervisor daemon to load new start_bot code and launch upgraded engine
                    try:
                        log_daemon("🔄 Restarting supervisor daemon to load new start_bot code...")
                        os.execv(sys.executable, [sys.executable, os.path.abspath(__file__), "--daemon-reloaded"])
                    except Exception as e:
                        log_daemon(f"Direct execv failed ({e}), starting engine directly...")
                        time.sleep(2)
                        self.start_engine_process()
                        log_daemon("✨ Hot-reload complete! Bot is now running the upgraded engine.")

            except KeyboardInterrupt:
                log_daemon("Supervisor received shutdown signal (Ctrl+C). Terminating engine...")
                self.stop_requested = True
                self.stop_engine_process()
                break
            except Exception as e:
                log_daemon(f"Supervisor loop error: {e}")
                time.sleep(5)


def _board_available() -> bool:
    if os.getenv("V14_ANSI_CONSOLE"):
        return False
    if not os.path.isfile(BOARD_PATH):
        return False
    try:
        import importlib.util
        return importlib.util.find_spec("textual") is not None
    except Exception:
        return False


def _start_detached_engine(dry_run: bool, api_key: str = "",
                           api_secret: str = "") -> bool:
    """Start the supervisor in its own process so the Board can own the TTY."""
    cmd = [sys.executable, os.path.abspath(__file__), "--supervisor-only"]
    if not dry_run:
        cmd.append("--live")
    env = os.environ.copy()
    env["DRY_RUN"] = "false" if not dry_run else "true"
    env["AUTO_LIVE"] = "false"
    env["V14_HEADLESS"] = "1"
    env["V14_SUPERVISOR_DETACHED"] = "1"
    if api_key:
        env["GATE_API_KEY"] = api_key
    if api_secret:
        env["GATE_API_SECRET"] = api_secret
    env["STATS_FILE"] = STATS_FILE
    if not os.getenv("ENABLED_STRATEGIES"):
        from live import strategy_pool
        selected = strategy_pool.load_selection()
        if selected:
            env["ENABLED_STRATEGIES"] = ",".join(selected)
    log_path = os.path.join(LOG_DIR, "supervisor.log")
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(log_path, "ab") as log_file:
        subprocess.Popen(
            cmd,
            cwd=BASE_DIR,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    log_daemon(f"Detached engine supervisor started; log: {log_path}")
    return True


def _supervisor_running(sock_path: str = "/tmp/v14_engine.sock") -> bool:
    """Reuse a live engine instead of starting duplicate supervisors."""
    if not os.path.exists(sock_path):
        return False
    try:
        import socket
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            client.settimeout(1.5)
            client.connect(sock_path)
            client.sendall(b'{"action":"dashboard_snapshot"}\n')
            return bool(client.recv(1024))
        finally:
            client.close()
    except Exception:
        return False


def _saved_runtime_mode(default_dry: bool = True) -> tuple[bool, str, str]:
    """Resume the persisted mode and its saved Gate credentials.

    A release update restarts the supervisor without a menu. The prior LIVE/DRY
    choice must survive that restart, and LIVE must reuse the saved API key and
    secret instead of falling back to a blank or DRY configuration.
    """
    raw = os.getenv("DRY_RUN")
    if raw is None:
        dry_run = bool(default_dry)
    else:
        dry_run = raw.strip().lower() in ("true", "1", "yes", "dry", "dryrun")
    api_key = os.getenv("GATE_API_KEY", "") or ""
    api_secret = os.getenv("GATE_API_SECRET", "") or ""
    if raw is None and os.getenv("AUTO_LIVE", "false").lower() in (
            "true", "1", "yes") and api_key and api_secret:
        dry_run = False
    return dry_run, api_key, api_secret


def _run_board() -> int:
    print("Starting V14 Textual Board. Press Q to quit the Board; the engine keeps trading.")
    print("Use V14_ANSI_CONSOLE=1 for the ANSI dashboard fallback.")
    return subprocess.call([sys.executable, BOARD_PATH], cwd=BASE_DIR)


def _run_textual_default(dry_run: bool, api_key: str = "",
                         api_secret: str = "") -> bool:
    """Launch the Board with a detached engine; return False to use ANSI."""
    if not _board_available():
        if not os.getenv("V14_ANSI_CONSOLE"):
            print("Textual Board unavailable; using the ANSI dashboard.")
        return False
    if not _supervisor_running():
        _start_detached_engine(dry_run, api_key, api_secret)
    _run_board()
    return True


def run_supervisor(dry_run: bool, api_key: str = "", api_secret: str = "") -> None:
    if not prepare_strategy_launch():
        return
    if dry_run:
        print("\nRunning in safe DRY RUN (Paper Trading) mode.")
    if _run_textual_default(dry_run, api_key, api_secret):
        return
    supervisor = BotSupervisor(dry_run=dry_run, api_key=api_key, api_secret=api_secret)
    supervisor.run()


def run_local() -> None:
    """Run the slot engine on this PC without Vultr or the remote updater."""
    if not prepare_strategy_launch():
        return
    mode = input("Run local [P]aper or [L]ive (live needs Gate credentials): ").strip().lower()
    dry_run = mode != "l"
    api_key = api_secret = ""
    if not dry_run:
        print("\n[CAUTION] LIVE EXECUTION with real funds on this PC!")
        if input("Type 'LIVE' to continue: ").strip() != "LIVE":
            print("Live trading cancelled.")
            return
        api_key = input("Enter your Gate.io API Key: ").strip()
        api_secret = getpass.getpass("Enter your Gate.io API Secret (hidden): ").strip()
        if not api_key or not api_secret:
            print("API Key and Secret cannot be empty.")
            return
        os.environ["GATE_API_KEY"] = api_key
        os.environ["GATE_API_SECRET"] = api_secret
    os.environ["DRY_RUN"] = "false" if not dry_run else "true"
    os.environ["STATS_FILE"] = STATS_FILE
    if _run_textual_default(dry_run, api_key, api_secret):
        return
    print(f"\nStarting local slot engine ({'DRY RUN' if dry_run else 'LIVE'}).")
    print("No Vultr server or remote updater is used. Ctrl+C stops the bot.")
    env = os.environ.copy()
    cmd = [sys.executable, ENGINE_PATH]
    try:
        proc = subprocess.Popen(cmd, env=env, cwd=BASE_DIR)
        proc.wait()
    except KeyboardInterrupt:
        print("\nStopping local engine...")
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()


def main():
    if "--supervisor-only" in sys.argv:
        # The resident updater starts this path without a menu. Honour the
        # persisted DRY/LIVE choice and reuse the saved credentials on LIVE so
        # an update restart cannot silently downgrade a live bot to paper.
        if "--live" in sys.argv:
            dry_run = False
        elif "--dry" in sys.argv:
            dry_run = True
        else:
            dry_run, _, _ = _saved_runtime_mode(default_dry=True)
        api_key = os.getenv("GATE_API_KEY", "")
        api_secret = os.getenv("GATE_API_SECRET", "")
        if not prepare_strategy_launch():
            return
        print(f"Detached supervisor: {'DRY RUN' if dry_run else 'LIVE'} "
              f"| Version: {get_current_version()}", flush=True)
        supervisor = BotSupervisor(
            dry_run=dry_run,
            api_key=api_key,
            api_secret=api_secret)
        supervisor.run()
        return
    # A legacy --daemon-reloaded supervisor must hand off to the resident
    # watcher; otherwise it keeps running its old update loop forever.
    if "--daemon-reloaded" in sys.argv and not os.getenv("V14_UPDATER_MANAGED"):
        watcher = os.path.join(BASE_DIR, "live", "start.py")
        if os.path.isfile(watcher):
            print("   [LAUNCHER] Handing off to resident watcher: live/start.py")
            os.environ["V14_LAUNCHER_HANDOFF"] = "1"
            os.execv(sys.executable, [sys.executable, watcher])

    # If self-reloaded after an update, bypass prompts and resume seamlessly.
    if "--daemon-reloaded" in sys.argv:
        if not prepare_strategy_launch():
            sys.exit(1)
        dry_run = os.getenv("DRY_RUN", "true").lower() in ("true", "1", "yes")
        api_key = os.getenv("GATE_API_KEY", "")
        api_secret = os.getenv("GATE_API_SECRET", "")
        print("=" * 70)
        print("   V14 MULTI-SLOT CCXT REALTIME TRADING ENGINE & AUTO-UPDATER")
        print(f"       ✨ SUPERVISOR RELOADED CLEANLY | Active Version: {get_current_version()}")
        print(f"       Mode: {'DRY RUN' if dry_run else 'LIVE PRODUCTION'} | Credentials: Retained in Memory")
        print("=" * 70)
        supervisor = BotSupervisor(dry_run=dry_run, api_key=api_key, api_secret=api_secret)
        supervisor.run()
        return

    # Unattended restart: when .env holds real credentials and AUTO_LIVE is
    # enabled, resume live trading instead of blocking on the menu.
    auto_live = os.getenv("AUTO_LIVE", "false").lower() in ("true", "1", "yes")
    if auto_live:
        auto_key = os.getenv("GATE_API_KEY", "")
        auto_secret = os.getenv("GATE_API_SECRET", "")
        if auto_key and auto_secret:
            print("   [AUTO_LIVE] Credentials found in .env; resuming live execution.")
            os.environ["DRY_RUN"] = "false"
            run_supervisor(dry_run=False, api_key=auto_key, api_secret=auto_secret)
            return
        print("   [AUTO_LIVE] Enabled but GATE_API_KEY/GATE_API_SECRET missing; showing menu.")

    while True:
        print("=" * 70)
        print("   V14 MULTI-SLOT CCXT REALTIME TRADING ENGINE & AUTO-UPDATER")
        print(f"                     Active Version: {get_current_version()}")
        pool = _strategy_pool_module()
        selected = pool.load_selection() or pool.installed_keys()
        print(f"   Selected strategies: {', '.join(selected) if selected else 'NONE'}")
        print("=" * 70)
        print(" [1] Manage strategies")
        print(" [2] Paper trading (dry run)")
        print(" [3] Live execution")
        print(" [4] Run locally (this PC, no Vultr needed)")
        print(" [5] Exit")
        choice = input("Select an option: ").strip()

        if choice == "1":
            manage_strategy_pool()
            continue
        if choice == "2":
            run_supervisor(dry_run=True)
            return
        if choice == "4":
            run_local()
            return
        if choice == "3":
            print("\n[CAUTION] You selected LIVE EXECUTION with real funds!")
            confirm = input("Are you sure? (type 'LIVE' to continue): ").strip()
            if confirm != "LIVE":
                print("Live trading cancelled. Returning to menu.")
                continue
            api_key = input("\nEnter your Gate.io API Key: ").strip()
            api_secret = getpass.getpass("Enter your Gate.io API Secret (hidden): ").strip()
            if not api_key or not api_secret:
                print("API Key and Secret cannot be empty. Returning to menu.")
                continue
            os.environ["DRY_RUN"] = "false"
            os.environ["GATE_API_KEY"] = api_key
            os.environ["GATE_API_SECRET"] = api_secret
            print("\nAPI credentials accepted securely in memory.")
            print("🛡️ Bot Rules Active: Strategy slots dynamically govern leverage (3x to 5x Isolated).")
            print("🔄 Persistent Auto-Updater: Actively monitoring for new versions every 60s.")
            run_supervisor(dry_run=False, api_key=api_key, api_secret=api_secret)
            return
        if choice == "5":
            print("Exiting.")
            return
        print("Unknown option. Please choose 1, 2, 3, 4, or 5.")


if __name__ == "__main__":
    main()
