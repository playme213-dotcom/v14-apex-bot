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

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except Exception:
    pass

# Configuration
CHECK_INTERVAL_SECONDS = 60
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENGINE_PATH = os.path.join(BASE_DIR, "slot_engine.py")
UPDATES_DIR = os.path.join(BASE_DIR, "updates")
NEXTGEN_PATH = os.path.join(UPDATES_DIR, "v14_multislot_engine_nextgen.py")
BASE_ENGINE_PATH = os.path.join(BASE_DIR, "for_improvement", "v14_multislot_engine_nextgen.py")
STRATEGY_DIR = os.path.join(BASE_DIR, "strategies")
STATS_FILE = os.getenv("STATS_FILE", os.path.join(BASE_DIR, "bot_statistics.json"))
VERSION_FILE = os.path.join(BASE_DIR, "VERSION")
LOG_DIR = os.getenv("LOG_DIR", os.path.join(BASE_DIR, "logs"))

os.makedirs(LOG_DIR, exist_ok=True)
DAEMON_LOG = os.path.join(LOG_DIR, "autoupdate_daemon.log")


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
    for folder in ("strategies", "pool/strategies", "pool/candidates"):
        path = os.path.join(BASE_DIR, folder)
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
             f"R={pool.format_reward(metrics['tp1_r'], metrics['tp2_r'])}",
             f"BE={pool.format_optional(metrics['be_r'], 'g', 'R')}"]
    extra = pool.format_metrics_extra(metrics)
    if extra:
        parts.append(extra)
    return " ".join(parts)


def print_strategy_pool(sort_key: str = "") -> None:
    pool = _strategy_pool_module()
    catalog = pool.load_catalog(pool.master_catalog_path())
    installed = set(pool.installed_keys())
    selected = set(pool.load_selection())
    top_keys = set(pool.top_strategy_keys(5, catalog))
    entries = pool.sort_catalog(catalog["strategies"], sort_key, _strategy_meta)
    sort_label = pool.CATALOG_SORTS.get(sort_key, "default")
    print("\n" + "=" * 110)
    print(" STRATEGY POOL / MASTER CATALOG")
    print(f" Mirror: {pool.master_catalog_path()}")
    print(" Legend: ★ = top 5 by validated one-year portfolio PnL")
    print(f" Sort: {sort_label}  [W] Win rate  [D] Drawdown  [R] Reward/Risk")
    print("=" * 110)
    if not entries:
        print(" No catalog entries. Use [F] Sync master pool or add a strategy file.")
    for index, entry in enumerate(entries, 1):
        key = entry["key"]
        marks = []
        if key in installed:
            marks.append("active")
        if key in selected or (not selected and key in installed):
            marks.append("selected")
        status = ",".join(marks) if marks else "available"
        print(pool.catalog_row(entry, number=index, status=status,
                               starred=key in top_keys,
                               detail=pool.catalog_metrics(entry, _strategy_meta(key))))
    unknown = sorted(installed - set(catalog["_by_key"]))
    for key in unknown:
        print(f" [--] {key:20s} active (not in master catalog)")
    print("-" * 110)
    if selected:
        print(" Pending selection:", ", ".join(sorted(selected)))
    else:
        print(" Pending selection: all installed strategies")
    if top_keys:
        print(" Top 5:", ", ".join(pool.top_strategy_keys(5, catalog)))
    print("=" * 110)


def select_strategies(sort_key: str = "") -> None:
    pool = _strategy_pool_module()
    catalog = pool.load_catalog(pool.master_catalog_path())
    entries = pool.sort_catalog(catalog["strategies"], sort_key, _strategy_meta)
    if not entries:
        print("Catalog is empty. Sync the master pool first.")
        return
    raw = input("Enter strategy numbers, e.g. 1,2,5,7,8,9,10 (blank cancels): ").strip()
    if not raw:
        return
    chosen = []
    rejected = []
    for token in raw.replace(" ", "").split(","):
        if not token:
            continue
        if not token.isdigit():
            rejected.append(token)
            continue
        index = int(token)
        if not 1 <= index <= len(entries):
            rejected.append(token)
            continue
        chosen.append(entries[index - 1]["key"])
    if rejected:
        print("Invalid selection tokens:", ", ".join(rejected))
    if len(set(chosen)) != len(chosen):
        print("Duplicate numbers ignored.")
    if not chosen:
        print("No valid strategies selected.")
        return
    try:
        copied = pool.activate_selection(chosen, remove_unselected=True)
    except Exception as exc:
        print(f"Could not stage selected strategies into {STRATEGY_DIR}: {exc}")
        return
    print("Copied to strategies/:", ", ".join(str(path.name) for path in copied))
    print("Saved selection:", ", ".join(pool.load_selection()))


def add_strategy(sort_key: str = "") -> None:
    pool = _strategy_pool_module()
    catalog = pool.load_catalog(pool.master_catalog_path())
    entries = pool.sort_catalog(catalog["strategies"], sort_key, _strategy_meta)
    installed = set(pool.installed_keys())
    top_keys = set(pool.top_strategy_keys(5, catalog))
    available = [(i, entry) for i, entry in enumerate(entries, 1)
                 if entry["key"] not in installed]
    if not available:
        print("Every catalog strategy is already active in strategies/.")
        return
    print("Legend: ★ = top 5 by validated one-year portfolio PnL")
    for index, entry in available:
        print(pool.catalog_row(entry, number=index,
                               starred=entry["key"] in top_keys,
                               detail=pool.catalog_metrics(entry, _strategy_meta(entry["key"]))))
    raw = input("Strategy number to copy into strategies/ (blank cancels): ").strip()
    if not raw:
        return
    if not raw.isdigit() or not 1 <= int(raw) <= len(entries):
        print("Invalid strategy number.")
        return
    key = entries[int(raw) - 1]["key"]
    try:
        path = pool.install_strategy(key, force=False)
        chosen = sorted(set(pool.load_selection()) | {key})
        pool.activate_selection(chosen, remove_unselected=True)
        print(f"Installed and applied {key} -> {path}")
        print("Saved selection:", ", ".join(pool.load_selection()))
    except Exception as exc:
        print(f"Install failed for {key}: {exc}")


def remove_strategy() -> None:
    pool = _strategy_pool_module()
    installed = pool.installed_keys()
    if not installed:
        print("No strategies are installed.")
        return
    for index, key in enumerate(installed, 1):
        print(f" [{index:2d}] {key}")
    raw = input("Strategy number to remove (blank cancels): ").strip()
    if not raw:
        return
    if not raw.isdigit() or not 1 <= int(raw) <= len(installed):
        print("Invalid strategy number.")
        return
    key = installed[int(raw) - 1]
    confirm = input(f"Remove {key} from {STRATEGY_DIR}? type REMOVE: ").strip()
    if confirm != "REMOVE":
        print("Removal cancelled.")
        return
    path = pool.remove_strategy(key)
    print(f"Removed {key} ({path})" if path else f"Could not remove {key}")


def manage_strategy_pool() -> list[str]:
    pool = _strategy_pool_module()
    sort_key = ""
    if not pool.load_selection():
        try:
            auto = pool.ensure_selection()
            if auto:
                print(f"No strategy saved; auto-selected top {len(auto)}: {', '.join(auto)}")
        except Exception as exc:
            print(f"Could not auto-select top strategies: {exc}")
    while True:
        print_strategy_pool(sort_key)
        print(" [S] Select  [A] Add  [X] Remove  [F] Sync  [L] Links  "
              "[W] WR  [D] DD  [R] R/R  [B] Back")
        action = input("Strategy pool action: ").strip().lower()
        if action == "s":
            select_strategies(sort_key)
        elif action == "a":
            add_strategy(sort_key)
        elif action == "x":
            remove_strategy()
        elif action in pool.CATALOG_SORTS:
            sort_key = action
        elif action == "f":
            try:
                result = pool.sync_master_pool(download_strategies=True)
                print(f"Master catalog: {result['catalog']} strategies")
                print(f"Downloaded to pool/: {len(result['downloaded'])}")
                for error in result["errors"]:
                    print(f"  download error: {error}")
            except Exception as exc:
                print(f"Master pool sync failed: {exc}")
        elif action == "l":
            manifest = pool.load_master_manifest()
            catalog_url = input(f"Catalog URL [{manifest['catalog_url']}]: ").strip()
            strategy_base = input(f"Strategy base URL [{manifest['strategy_base_url']}]: ").strip()
            try:
                path = pool.configure_master(catalog_url or manifest["catalog_url"],
                                             strategy_base or manifest["strategy_base_url"])
                print(f"Saved master links -> {path}")
            except Exception as exc:
                print(f"Could not save master links: {exc}")
        elif action in ("b", "", "q"):
            break
        else:
            print("Unknown action.")


def prepare_strategy_launch() -> bool:
    """Validate the selected pool before the engine starts."""
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    from live import strategy_pool
    selected = strategy_pool.load_selection()
    # A selection can drift from strategies/ after a manual remove, a partial
    # sync, or a fresh checkout. Restore missing picks from the master pool so
    # the strategies chosen in start_bot are the ones that actually run.
    installed = set(strategy_pool.installed_keys())
    missing = [key for key in (selected or []) if key not in installed]
    if missing:
        try:
            strategy_pool.install_strategies(missing, force=True)
            print("Restored selected strategies:", ", ".join(missing))
        except Exception as exc:
            print(f"Could not restore selected strategies {missing}: {exc}")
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
        self.process = subprocess.Popen(
            cmd,
            env=self.env,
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
        1. Local updates/v14_multislot_engine_nextgen.py having newer timestamp or differing content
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
                        return True, "Local Staged Engine (updates/v14_multislot_engine_nextgen.py)"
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
                # Copy updated files into bot directory if needed
                if repo_path != BASE_DIR:
                    subprocess.run(f"cp {repo_path}/*.py {BASE_DIR}/ 2>/dev/null || true", shell=True)
                    subprocess.run(f"cp {repo_path}/VERSION {BASE_DIR}/ 2>/dev/null || true", shell=True)
                log_daemon("Git pull and file synchronization complete!")
            except Exception as e:
                log_daemon(f"Error during git pull: {e}")
        elif "GitHub Direct HTTP" in update_source or ("GitHub" in update_source and not os.path.exists(git_dir)):
            # Direct HTTP Download Fallback (No git binary required!)
            import urllib.request
            files_to_sync = ["VERSION", "start_bot.py", "v14_multislot_engine.py"]
            base_url = "https://raw.githubusercontent.com/playme213-dotcom/v14-apex-bot/main/"
            for fname in files_to_sync:
                try:
                    f_url = base_url + fname
                    req = urllib.request.Request(f_url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        content = resp.read()
                    with open(os.path.join(BASE_DIR, fname), "wb") as f_out:
                        f_out.write(content)
                    log_daemon(f"📥 Successfully downloaded {fname} via direct HTTP!")
                except Exception as e:
                    log_daemon(f"Failed to download {fname} via HTTP: {e}")

        # If local nextgen file differs, copy it over
        if os.path.exists(NEXTGEN_PATH):
            try:
                os.makedirs(os.path.dirname(BASE_ENGINE_PATH), exist_ok=True)
                with open(NEXTGEN_PATH, "r") as f_src, open(BASE_ENGINE_PATH, "w") as f_dst:
                    f_dst.write(f_src.read())
                log_daemon(f"Copied {NEXTGEN_PATH} -> {BASE_ENGINE_PATH}")
            except Exception as e:
                log_daemon(f"Error copying nextgen engine: {e}")

        # Check if local staged start_bot was provided
        staged_start_bot = os.path.join(UPDATES_DIR, "start_bot.py")
        if os.path.exists(staged_start_bot):
            try:
                with open(staged_start_bot, "r") as src, open(__file__, "w") as dst:
                    dst.write(src.read())
                log_daemon("Updated start_bot.py with staged supervisor code!")
            except Exception as e:
                log_daemon(f"Error copying staged start_bot: {e}")

        # Check if local staged VERSION was provided
        staged_version = os.path.join(UPDATES_DIR, "VERSION")
        if os.path.exists(staged_version):
            try:
                with open(staged_version, "r") as src, open(VERSION_FILE, "w") as dst:
                    dst.write(src.read())
                log_daemon("Updated VERSION with staged version file!")
            except Exception as e:
                log_daemon(f"Error copying staged VERSION: {e}")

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


def run_supervisor(dry_run: bool, api_key: str = "", api_secret: str = "") -> None:
    if not prepare_strategy_launch():
        return
    if dry_run:
        print("\nRunning in safe DRY RUN (Paper Trading) mode.")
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
