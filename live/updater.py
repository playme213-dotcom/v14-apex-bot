#!/usr/bin/env python3
"""One-shot release patcher for the live bundle.

``live/start.py`` is the permanent watcher.  It fetches this file when the
remote ``VERSION`` is newer, runs it once, deletes the temporary runner, and
restarts the bot supervisor.

The release manifest is embedded in ``FILES`` below.  Future releases therefore
only need to change this one file: bump ``VERSION`` and refresh ``FILES``.
``start.py`` and the watcher loop do not need to be edited.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import atexit
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Mapping

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
VERSION = "v14.10.144"
REMOTE_BASE = "https://raw.githubusercontent.com/playme213-dotcom/v14-apex-bot/main/"
REMOTE_REPO = "playme213-dotcom/v14-apex-bot"
LOG_DIR = Path(os.getenv("LOG_DIR", str(ROOT_DIR / "logs")))
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "updater.log"

# Runtime modules repaired into the single trading/Board venv when missing.
# Textual and Rich are included because the Board is now a first-class view;
# the engine never imports them and remains headless if the Board is unavailable.
REQUIRED_MODULES = {
    "ccxt": "ccxt",
    "pandas": "pandas",
    "numpy": "numpy",
    "dotenv": "python-dotenv",
    "websockets": "websockets",
    "wcwidth": "wcwidth",
    "rich": "rich",
    "textual": "textual",
    "cryptography": "cryptography",
}

# Embedded release definition: every deployable file and its SHA-256.
# `updater.py`, `MANIFEST.sha256`, and operator selections are deliberately
# absent: updater.py is fetched separately by start.py and the other two are
# generated/preserved at runtime.
FILES: dict[str, str] = {




















    '.tmux.conf': 'e70123cde3e0a6de19dff415fe994696ca6691a70511f097b1c6b5db5a67329a',
    'VERSION': 'cf8f08c6b44aaa6a4cac638b29ec00ca2c6f113411e7045da672d7c425b17c60',
    'bot.py': 'b2b5aefb298b1a878ed8b78cc4f50ab140128a022689061802ae2a30f4a5a022',
    'cmd_close.py': '35f976fd9ed41bc7332288720000ba01a9f22dc91fe6568304eb36274b6a69a2',
    'cmd_strategies.py': 'fbe6c9c5f6dff3126810f5c0699d2bf37f226ff7234ccf62cc2734ffb78d2ad0',
    'for_improvement/slot_engine.py': '782cff4626f86a8f45ac428ce8cfac6f68eee7ac9ff16e8650343b74ff9f0159',
    'live/__init__.py': '7fc9d6b7d102a560401d825d3d34f42fe905322f5136ea823e7b2cf58c561cee',
    'live/app.py': '77057d4449bddbf6168d1eda5f7acba5743a8cfeafeee939f37f185b4c3e78bc',
    'live/board.tcss': '17ad50bd6807fd06d6356dadccc8230aec1ee43cd634fa8408dec4621fbf9f47',
    'live/copier_exit.py': '32c1dfe225477665a99c1a1a2f9b7c7b2961f73990636e3de038f5f22df4cd52',
    'live/copier_trading.py': '1418667d71b9b1ecdb44015f25651d4bfab65e625746fbfaa2c6941a07936853',
    'live/copier_wallet.py': '8add42214fa80b4a53b580c588b8ef5cea77e63e05109d73317534b44f618c1a',
    'live/follower_onboarding.py': 'e07447761b973c4b90954949d25b38feb0cd3bde894fb6f7fda9f9b74e8739db',
    'live/follower_vault.py': '7f18b2460297998b9cfb5366a1e98bd8a1922826dca9dbcfce393922cdc1bd4f',
    'live/google_drive_backup.py': 'd7cd0fecccf5fd91c3f36854b19a2ffc79436260d4a1d4bf4700945eb4de1dce',
    'live/governor.py': '7f97fd64eaf08f5f578b505320d5ca1c00ecc628e70f33b6de6a21f3344d76ba',
    'live/learning.py': '7c355a95a49d25e2fb0a389effb76639cceb9e460d9cc1b2365589ce75114da5',
    'live/paths.py': '3a978b25dd6b66038704183f5f06e28323bc6bc1a6ce8958eee0a3f489f7dfa6',
    'live/pool/catalog.json': 'c3bd116de6701226d876bd9e42878d01637004e1c728d61609f862b253eeec27',
    'live/pool/eligibility_audit.json': 'd25cb3de783683d7f8924c816837135812e6e742c518508870d7eb4cd41efe03',
    'live/slot_engine.py': 'ae125f77c7b0dc8a995dcd0068ba8d9ed4e1c9ff5c982d187cdf677303d1f53f',
    'live/sr_levels.py': '0003335076fede02773e00bb814d117a37ff73efcea2ff3486be090b3b9d80f5',
    'live/start.py': 'ed617d0f7ebd930f85d4c028a735bb88c3a7d4472ab9e5ebe757475ca594fdc6',
    'live/start_bot.py': 'f2fa02a2e81829b512bc31e44ca386ee5f1e5d0d28f30258028d1518eb79ba6a',
    'live/strategies/_TEMPLATE.py': 'c81386acd54633eb0593296ca20a9fda8526985b8fca1a3963b206ff3cc64928',
    'live/strategies/_sr_common.py': '789847e199447f822af76787e2bc479c47cfcb626eed96850b25f7ee267f3ad3',
    'live/strategies/_sr_entries.py': 'd9da3cd42fd16f85e8f768f13b61bcdbb89262e166219333e722cfb4eeaeb9c5',
    'live/strategies/alt_rejection_short.py': 'ed9a3c0af40fe798b4f3f88e4994e66afc036c62492f89c29a203c8264da1778',
    'live/strategies/carter_sqz.py': '6540e9699e39a5e6321c658f76a51d361b0ed7148d85b7d13f7962b7423b0ccb',
    'live/strategies/cvd_accel_sniper.py': 'b773d9e1c2d465bf29909cf0374fb965f98394fe0801415b5e660930c9e0a07a',
    'live/strategies/mom_ppo.py': '655be83c0e43f14ce308e00a84f16e1a27a2843dc67d5615c2351ad741009e6b',
    'live/strategies/obi_round_1.py': '2f09e490906af5d50294ab786d3bf238b4d798b641d684341d452c75ccd322b1',
    'live/strategies/prop_vwas.py': '2870872b8e9834ca3558b7a5a7f31a9face041ac4d60d40523c6d9b3aeaa78b6',
    'live/strategies/trend_kst.py': 'b315657bed86e43735b38b15b6a50af743b3fe4f06d512950747bd01b5cb25a1',
    'live/strategies/sr_boll_15m.py': '823a393f22ab56d22fb4c6a185314561effc6d24fe19dc661f05b28c1dcba9e5',
    'live/strategies/sr_boll_1h.py': 'd60eb586f6d2929ac041e8ffc967dd304cb73d3d597f7d2593bdf6d335cf3711',
    'live/strategies/sr_boll_4h.py': '5051d995c5656fe47b87ee5857adc31bcbfe0c0661e053f63070a282e98f773b',
    'live/strategies/sr_boll_5m.py': 'a25ecce106087946cff3ade6df90a702f70a88899c26cf508c6d8f568700cafd',
    'live/strategies/sr_donchian_1h.py': '611c7acb91d78be484d8c5607860e4ded7a72da4b4d25e71d92ef9b829793bd9',
    'live/strategies/sr_donchian_5m.py': 'c0ad596203e79de5888bd2399345a1878d800d3f66f7ef9ee791c1165a8661ee',
    'live/strategies/sr_ema_15m.py': '61d514863c6dc5b84fab2871f52765493eae5568b69ba6303f28bf259fb96090',
    'live/strategies/sr_ema_1h.py': '407ff2e80d5a5a2ae51c58a35e1740ee1d84aaae97e13364e4b38977814d55f8',
    'live/strategies/sr_ema_4h.py': 'f6891f012a305ec55eeaab33df289e3325f625aabe03d91f82581eefd8c2fe4e',
    'live/strategies/sr_orderblock_4h.py': 'b7c98e43dc7a9578a6af79ead1ca5829bff16aefc3599f4818ee2bcd70c0e998',
    'live/strategies/sr_pivot_15m.py': '727f46ccc6d643a49f06e910067f2d399ed081d162d8be494c413dc986a9f815',
    'live/strategies/sr_pivot_1h.py': '190eb0bdd8b5f591f4d2f5e40f99a0e84857c0c31b5636a6cfee5b01cb1eba34',
    'live/strategies/sr_swing_4h.py': '64777432b7478b3e08190b4653f45f8556dd2db1efe8f92eb19093b9deff91dc',
    'live/strategies/sr_vwap_1h.py': 'e3a72c15d8efdbdec2957bb087e4500065cdae7b828e11c03e412a1b8dccf395',
    'live/strategies/sr_vwap_4h.py': '70013b0d70760b7edf25c2edc265cc5791951fcf8817eb8bdf1976f61bf8c2ee',
    'live/strategy_api.py': '46e11987c7ff8f1fb765f552d2c616988ea850fc328197a4c2907ec4e9d875aa',
    'live/strategy_loader.py': '9e4e822bc028438adfdb4dcc29bdda2988b498580b78313746b352331c78f84f',
    'live/strategy_pool.py': '1b5eb3e4d19269bcb065211a7d0295f4d04f78aeecedde170939faca58bec6ce',
    'live/strategy_pool/catalog.json': 'e4b4f1bb1ea53896f28cabfbed6a4334843da5a611647e3989a63b747e034168',
    'live/strategy_pool/governor_priors.json': 'd7692951828b13c4f5a9726aeb2b384244fa9d2bb8b058def21b1513615d85ca',
    'live/strategy_pool/master.json': '4c7f95565b18b067b7c91295d81c5e936029b58640c92341db8dc591bff40cc8',
    'live/strategy_pool/sub_market_priors.json': '6196c1269495ba99a8fed3b551674dd95a634fe603d726f6d7e56a87db984cd1',
    'live/sub_market_training.py': '23820ed47132785d6a90e05f5da9a830bba10f68cbb8606640ccedce87b1c1fa',
    'live/telegram_alerts.py': 'f20de5836039665d932e588d969109816b5e89ba80bb25a6f56b1496acdbc213',
    'live/telegram_bot.py': 'ba31c5af66025649b61c75d770bd200aeeb6c36878758407eaaaa7e05e9f903b',
    'live/tron_payments.py': 'fa401d2afe91e17e5c0cc02dfaeaef71c7374c91ad24e36e3c822e3cd406b8ce',
    'live/tui/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'live/tui/app.py': '410b79dd674a131d7ac52c742ed5e739342b5a591493facac9ab72e97d3c498c',
    'live/tui/board.tcss': 'ee8484999c0603fbd4d55a5d8a8540c62ea23dcf271571f1eef1e230b437964c',
    'live/tui/client.py': 'af307f8d162032fc9d35e307d70d85966328bea9be311a5af097f597536bad5d',
    'live/version.md': 'c9eff2e7d4b8812efbb1ce93afe7d1a8a4121bc0dfd6bf6fd2bd5e9cfce8af91',
    'requirements-tui.txt': 'c5c742491543e26250221ef40f4474edd5367641f61a22d61f25341e4d5a08f7',
    'sim/feature_cache.py': '948c9e93fc9232d16a8e219cee9bf48ba7bba3f1ad1a3b773697f45e52b6e3bf',
    'sim/replay_market.py': '98dad32100c41a565a4845c80bc4269ff47a5005a0574e7ac48f569b5850369a',
    'slot_engine.py': '5a5069c7ce5b0372c6038498f1bf970fa895b44babfd81f69f4a229d650edd73',
    'start_bot.py': '2344e8a0791891ad2cb06bf21e0e1c1b590f4d46300f7c02d3c4951b20bc6d30',
    'strategy_pool/catalog.json': 'e4b4f1bb1ea53896f28cabfbed6a4334843da5a611647e3989a63b747e034168',
    'strategy_pool/master.json': '4c7f95565b18b067b7c91295d81c5e936029b58640c92341db8dc591bff40cc8',
    'v14_board.py': 'd0938a83d786132236b986d7823c1585daabfff3e1eeb2d30c29b3eada7b546d',
}





PRESERVED_FILES = (
    "strategy_pool/selection.json",
    "live/strategy_pool/sub_market_config.json",
    "live/strategy_pool/selection.json",
    # Governor learning rewrites this every cycle; never overwrite a newer
    # learned state with the release copy.
    "live/strategy_pool/governor_state.json",
)
RUNTIME_NAMES = {".env", "bot_statistics.json", "stats.json"}
RUNTIME_DIRS = {"__pycache__", "cache", "logs", "state"}
RUNTIME_SUFFIXES = (".pyc", ".pyo", ".log")


def log(message: str, *, console: bool = True) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] [UPDATER] {message}"
    if console:
        print(line, flush=True)
    try:
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def parse_version(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", str(value)))


def current_version() -> str:
    return VERSION


def _safe_relative(name: str) -> bool:
    path = PurePosixPath(name)
    return bool(path.parts) and not path.is_absolute() and all(
        part not in ("", ".", "..") for part in path.parts)


def _runtime_path(name: str) -> bool:
    parts = name.replace("\\", "/").split("/")
    return (any(part in RUNTIME_DIRS for part in parts)
            or Path(name).name in RUNTIME_NAMES
            or name.endswith(RUNTIME_SUFFIXES))


def manifest_text() -> str:
    """Render the embedded manifest for local integrity checks."""
    return "\n".join(f"{digest}  {name}"
                      for name, digest in sorted(FILES.items())) + "\n"


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch_bytes(url: str, opener=None) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with (opener or urllib.request.urlopen)(request, timeout=15) as response:
        return response.read()


def fetch_release_bytes(name: str, base_url: str = REMOTE_BASE,
                        opener=None) -> bytes:
    """Fetch a release file without trusting GitHub's raw edge cache.

    Tests and custom mirrors pass ``opener``; those keep the single-URL path.
    For GitHub, read through the Contents API first. That endpoint follows the
    branch head, while raw.githubusercontent.com can serve the previous commit
    for several minutes immediately after a push.
    """
    if opener is None and base_url.rstrip("/") == REMOTE_BASE.rstrip("/"):
        url = (f"https://api.github.com/repos/{REMOTE_REPO}/contents/{name}"
               "?ref=main")
        try:
            payload = json.loads(fetch_bytes(url))
            content = payload.get("content", "")
            if payload.get("encoding") == "base64" and content:
                return base64.b64decode(content)
        except Exception:
            pass
    return fetch_bytes(base_url + name, opener)


def changed_files(target: Path, force: bool = False) -> list[str]:
    changed = []
    for name, expected in sorted(FILES.items()):
        if name == "live/updater.py":
            continue
        if not _safe_relative(name) or _runtime_path(name):
            continue
        local = target / name
        if force or not local.is_file() or sha256_path(local) != expected:
            changed.append(name)
    return changed


def stage_release(target: Path, staging: Path,
                  base_url: str = REMOTE_BASE, opener=None,
                  force: bool = False) -> list[str]:
    """Download changed files and verify every hash before the live swap."""
    downloaded = []
    for name in changed_files(target, force=force):
        expected = FILES[name]
        payload = fetch_release_bytes(name, base_url, opener)
        if sha256_bytes(payload) != expected:
            raise ValueError(f"hash mismatch for {name}")
        destination = staging / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)
        downloaded.append(name)
    return downloaded


def hot_swap(staging: Path, target: Path) -> list[str]:
    """Atomically replace staged files, preserving operator-owned state."""
    swapped = []
    for source in sorted(staging.rglob("*")):
        if not source.is_file():
            continue
        name = source.relative_to(staging).as_posix()
        if name in PRESERVED_FILES or _runtime_path(name):
            continue
        destination = target / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".update")
        shutil.copy2(source, temporary)
        os.replace(temporary, destination)
        swapped.append(name)
    return swapped


def validate_staging(staging: Path) -> None:
    """Reject a broken release before any live file is replaced."""
    bytecode_dir = Path(tempfile.mkdtemp(prefix="v14-bytecode-"))
    atexit.register(shutil.rmtree, bytecode_dir, True)
    for source in staging.rglob("*.py"):
        try:
            # Compile outside the staging tree. Otherwise py_compile writes
            # __pycache__ into staging and hot_swap would copy those .pyc files
            # into the live bundle.
            py_compile.compile(
                str(source), doraise=True,
                cfile=str(bytecode_dir / (source.stem + ".pyc")))
        except py_compile.PyCompileError as exc:
            raise ValueError(
                f"release syntax check failed for "
                f"{source.relative_to(staging)}") from exc


def missing_modules(modules: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return import names that are absent from the running interpreter."""
    import importlib.util
    declared = dict(modules or REQUIRED_MODULES)
    return {module: package for module, package in declared.items()
            if importlib.util.find_spec(module) is None}


def ensure_modules(modules: Mapping[str, str] | None = None,
                   timeout: int = 180) -> dict[str, Any]:
    """Install only missing declared modules, without turning an update red.

    A failed package install is reported in the result and log, but it does not
    discard the already verified code release. The caller can retry later.
    """
    missing = missing_modules(modules)
    result: dict[str, Any] = {"missing": sorted(missing), "installed": [],
                              "error": ""}
    if not missing:
        return result
    packages = sorted(set(missing.values()))
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
             *packages],
            cwd=str(ROOT_DIR), text=True, capture_output=True, timeout=timeout)
    except Exception as exc:
        result["error"] = str(exc)
        log(f"Dependency install failed: {exc}")
        return result
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        result["error"] = detail[-500:] or f"pip exited {completed.returncode}"
        log(f"Dependency install failed: {result['error']}")
        return result
    still_missing = missing_modules(modules)
    result["installed"] = sorted(package for module, package in missing.items()
                                 if module not in still_missing)
    if still_missing:
        result["error"] = "still missing: " + ", ".join(sorted(still_missing))
        log(f"Dependency check incomplete: {result['error']}")
    else:
        log(f"Installed optional modules: {', '.join(result['installed'])}")
    return result


def validate_release_rules(target: Path, overlay: Path | None = None) -> dict[str, Any]:
    """Check the v14.10 pure-hedge slot book and strategy cap.

    The updater runs inside the bot interpreter, so importing the deployed
    engine could load the old module still resident in memory. Parse the new
    files instead and fail the release if a structural rule drifted. v14.10
    uses a shared 5-slot book (long or short may occupy any slot) instead of
    the v14.9 7-short + dedicated LONG_ONLY book, so the checks describe the
    hedge book: 5 Governor-tier slots, a shared-slot init, and no required
    LONG_ONLY reservation.
    """
    name_pool = "live/strategy_pool.py"
    name_base = "for_improvement/slot_engine.py"

    def candidate(name: str) -> Path:
        if overlay is not None and (overlay / name).is_file():
            return overlay / name
        return target / name

    pool_text = candidate(name_pool).read_text(encoding="utf-8")
    base_text = candidate(name_base).read_text(encoding="utf-8")

    cap_match = re.search(r"^MAX_ENABLED_STRATEGIES\s*=\s*(\d+)\s*$",
                          pool_text, re.MULTILINE)
    cap = int(cap_match.group(1)) if cap_match else 0
    if cap != 15:
        raise ValueError(f"strategy cap must be 15, found {cap or 'missing'}")

    layout_match = re.search(
        r'layout in \("governor5".*?specs = \[(.*?)\]',
        base_text, re.DOTALL)
    specs = layout_match.group(1) if layout_match else ""
    rows = re.findall(
        r"\(\s*(\d+)\s*,\s*(\d+)\s*,\s*([0-9.]+)\s*,", specs)
    counts: dict[int, int] = {}
    for _slot, tier, _lev in rows:
        counts[int(tier)] = counts.get(int(tier), 0) + 1
    if len(rows) != 5:
        raise ValueError(
            f"governor book must define 5 base slots; found {len(rows)}")
    if {tier: counts.get(tier, 0) for tier in range(1, 6)} != {
            1: 1, 2: 1, 3: 1, 4: 1, 5: 1}:
        raise ValueError(f"governor book must have one slot per tier; {counts}")
    budgets = [float(value) for value in re.findall(
        r"\(\s*\d+\s*,\s*\d+\s*,\s*[0-9.]+\s*,\s*([0-9.]+)\s*,", specs)]
    if len(budgets) != 5 or any(abs(value - 0.20) > 1e-9 for value in budgets):
        raise ValueError(
            f"per-slot budget must be 1/5 of the 5x book (0.20); {budgets}")
    # Pure hedge mode: the subclass removes the legacy LONG_ONLY reservation
    # in ``_init_shared_slots`` and overrides ``is_long_slot`` to be False.
    name_engine = "live/slot_engine.py"
    try:
        engine_text = candidate(name_engine).read_text(encoding="utf-8")
    except OSError:
        engine_text = ""
    if "_shared_slot_book = True" not in engine_text:
        raise ValueError("shared hedge slot book marker is missing")
    if "def long_short_conflict" not in engine_text:
        raise ValueError("pure hedge-mode slot handling is missing")
    return {"strategy_cap": cap, "base_slots": len(rows),
            "shared_slots": True, "tier_counts": counts}


def apply_update(target: Path = ROOT_DIR, base_url: str = REMOTE_BASE,
                 opener=None, force: bool = False,
                 console: bool = False) -> dict[str, Any]:
    """Compare, stage, verify, and hot-swap the embedded release."""
    result: dict[str, Any] = {"updated": False, "version": VERSION,
                              "files": [], "error": ""}
    try:
        with tempfile.TemporaryDirectory(prefix="v14-update-") as temp:
            staging = Path(temp)
            downloaded = stage_release(target, staging, base_url, opener,
                                       force=force)
            if downloaded:
                validate_staging(staging)
                rules = validate_release_rules(target, overlay=staging)
                swapped = hot_swap(staging, target)
            else:
                rules = {}
                swapped = []
        # Mark this updater version as applied even when only updater.py
        # changed. Without this, start.py would retry the same patch forever.
        if downloaded:
            (target / "VERSION").write_text(VERSION + "\n", encoding="utf-8")
            manifest_path = target / "live" / "MANIFEST.sha256"
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(manifest_text(), encoding="utf-8")
        dependencies = ensure_modules()
        result.update(updated=bool(downloaded), files=swapped,
                      dependencies=dependencies, rules=rules)
        log(f"Hot swap complete: {VERSION} ({len(swapped)} files)",
            console=console)
    except Exception as exc:
        result["error"] = str(exc)
        log(f"Update failed: {exc}", console=console)
    return result


# Backwards-compatible name for callers/tests that used the first draft.
check_and_apply = apply_update


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="One-shot V14 release patcher")
    parser.add_argument("--target", default=str(ROOT_DIR))
    parser.add_argument("--base-url", default=REMOTE_BASE)
    parser.add_argument("--force", action="store_true",
                        help="redownload every release file")
    parser.add_argument("--quiet", action="store_true",
                        help="log to file only; suppress console/stdout output")
    args = parser.parse_args(list(argv) if argv is not None else None)
    result = apply_update(Path(args.target), args.base_url, force=args.force,
                          console=not args.quiet)
    if not args.quiet:
        print(json.dumps(result, indent=2))
    return 0 if not result.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
