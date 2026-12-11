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
VERSION = "v14.10.13"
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
}

# Embedded release definition: every deployable file and its SHA-256.
# `updater.py`, `MANIFEST.sha256`, and operator selections are deliberately
# absent: updater.py is fetched separately by start.py and the other two are
# generated/preserved at runtime.
FILES: dict[str, str] = {
    '.tmux.conf': 'e70123cde3e0a6de19dff415fe994696ca6691a70511f097b1c6b5db5a67329a',
    'VERSION': 'c7bc49e980975a3f6e5c1122427e71cc05adc82b433776e5871ce0f96dd6c80f',
    'bot.py': 'b2b5aefb298b1a878ed8b78cc4f50ab140128a022689061802ae2a30f4a5a022',
    'cmd_close.py': '35f976fd9ed41bc7332288720000ba01a9f22dc91fe6568304eb36274b6a69a2',
    'cmd_strategies.py': 'fbe6c9c5f6dff3126810f5c0699d2bf37f226ff7234ccf62cc2734ffb78d2ad0',
    'requirements-tui.txt': 'c5c742491543e26250221ef40f4474edd5367641f61a22d61f25341e4d5a08f7',
    'slot_engine.py': '5a5069c7ce5b0372c6038498f1bf970fa895b44babfd81f69f4a229d650edd73',
    'start_bot.py': '2344e8a0791891ad2cb06bf21e0e1c1b590f4d46300f7c02d3c4951b20bc6d30',
    'v14_board.py': 'd0938a83d786132236b986d7823c1585daabfff3e1eeb2d30c29b3eada7b546d',
    'for_improvement/slot_engine.py': '45b4e15dde239748babb08361179128d81cbcff2238f7e281085ebe79e0335f2',
    'live/__init__.py': '7fc9d6b7d102a560401d825d3d34f42fe905322f5136ea823e7b2cf58c561cee',
    'live/app.py': '2f5bf4ee49587b882de85fdcc51f5d2d9c19c6105d169924464a6c97e3b3f894',
    'live/board.tcss': 'fc02b72af9a8323e5b2522f1af4d94cf9215a4e376bd0c6177807befb11bc42e',
    'live/governor.py': '80471dc034ecb0a23a070484ea6e42a39d0ef790d3d9af81578a9d493ea6d614',
    'live/learning.py': 'a448143368793915e0275eb0a7c7e348beb62546c7e766488bc5ac268625231f',
    'live/paths.py': '3a978b25dd6b66038704183f5f06e28323bc6bc1a6ce8958eee0a3f489f7dfa6',
    'live/slot_engine.py': '5fbca7f31ed12c92b14ebb86559d28591eedf5cdd0879ff067cf03f4445618ea',
    'live/sr_levels.py': '0003335076fede02773e00bb814d117a37ff73efcea2ff3486be090b3b9d80f5',
    'live/start.py': '511e4f5e00b8afac349a30aa83f605a8b2dc1e93ad7aed1feb069e13742affee',
    'live/start_bot.py': 'f2fa02a2e81829b512bc31e44ca386ee5f1e5d0d28f30258028d1518eb79ba6a',
    'live/strategy_api.py': '46e11987c7ff8f1fb765f552d2c616988ea850fc328197a4c2907ec4e9d875aa',
    'live/strategy_loader.py': '9e4e822bc028438adfdb4dcc29bdda2988b498580b78313746b352331c78f84f',
    'live/strategy_pool.py': '1b5eb3e4d19269bcb065211a7d0295f4d04f78aeecedde170939faca58bec6ce',
    'live/updater.py': 'e39fcc5badbc31326e07d2a678c716f8a53cf50e882fe62a7d377946cd8d1df7',
    'live/version.md': '255ff4d67ab9641c30da62f80d86acae338ad09f5b987d3967d41c0b814193ef',
    'sim/feature_cache.py': '948c9e93fc9232d16a8e219cee9bf48ba7bba3f1ad1a3b773697f45e52b6e3bf',
    'sim/replay_market.py': '98dad32100c41a565a4845c80bc4269ff47a5005a0574e7ac48f569b5850369a',
    'strategy_pool/catalog.json': 'e4b4f1bb1ea53896f28cabfbed6a4334843da5a611647e3989a63b747e034168',
    'strategy_pool/master.json': '4c7f95565b18b067b7c91295d81c5e936029b58640c92341db8dc591bff40cc8',
    'live/pool/catalog.json': 'c3bd116de6701226d876bd9e42878d01637004e1c728d61609f862b253eeec27',
    'live/pool/eligibility_audit.json': 'd25cb3de783683d7f8924c816837135812e6e742c518508870d7eb4cd41efe03',
    'live/strategies/_TEMPLATE.py': 'c81386acd54633eb0593296ca20a9fda8526985b8fca1a3963b206ff3cc64928',
    'live/strategies/_sr_common.py': '789847e199447f822af76787e2bc479c47cfcb626eed96850b25f7ee267f3ad3',
    'live/strategies/_sr_entries.py': '0e80002bcc26a1b1def4c0b6a2921eecd8627d36137b0ffafff4fe5c6e6749bb',
    'live/strategies/sr_boll_15m.py': '11091e1e90096ea7df3948932b60aa810efb55dde27adebe6dc2c5a52095e670',
    'live/strategies/sr_boll_1h.py': '50aa2060a6f2a18172dee83758c776c52976fef8b0eac240b9c3942b39c701a3',
    'live/strategies/sr_boll_4h.py': '732dbb9a0a1948e8a98d5467473b9b9fd742cc9e522803c8b39b1472b0ef3525',
    'live/strategies/sr_boll_5m.py': 'e90d8e2f0deea279704a19b938a2bf8250e036f82d51c71a776f5444f3d13ee9',
    'live/strategies/sr_donchian_1h.py': 'a78546793e238f0a6d0d17da1b7dc6daaed0afe389f93b2cc25a6cb953ff3681',
    'live/strategies/sr_donchian_5m.py': '68e471606b2689c8381ccbc2ae98839368e35803cdd5072162ce2681613d40b3',
    'live/strategies/sr_ema_15m.py': 'b31dafd75f089958d86312282527a9bd015edbdd039aea010f100dd4e4986b06',
    'live/strategies/sr_ema_1h.py': '1ada1f6f2b5f6e12457b46ce9218e96354321debb717525ae36aa3c786efd840',
    'live/strategies/sr_ema_4h.py': 'eac22eb9fb8f7eb03854630748b9c61c9f60a1e03bac94152933f49b218e7453',
    'live/strategies/sr_orderblock_4h.py': '81e3b2909a1c1e3507312a8c3755aca1307ff38a4b5de4e7025dec3a722509a2',
    'live/strategies/sr_pivot_15m.py': '57ba23f5efbdc04df308d83dc59a0e1ba1f560d69ccd07c630a2a1957a3f3ae3',
    'live/strategies/sr_pivot_1h.py': '86f01c853e5feb11f4f8c0e1be559ee784af9f9034f68998d1aa60f07d0bee01',
    'live/strategies/sr_swing_4h.py': '7b20eb7ec7a201ac70e54b711edf0f586b3a689fcf06fbdcc8ce844887dea5d7',
    'live/strategies/sr_vwap_1h.py': 'bb49e9bd1bbb73a1cc4d9d8e8e571e04459dbdb284b9b2c00616acb6515b8fb4',
    'live/strategies/sr_vwap_4h.py': '6e75c9d22e84252dc83659be3ad33ae6bd1419d3aca64485b8120e5788dae4e7',
    'live/strategy_pool/catalog.json': 'e4b4f1bb1ea53896f28cabfbed6a4334843da5a611647e3989a63b747e034168',
    'live/strategy_pool/governor_priors.json': 'd7692951828b13c4f5a9726aeb2b384244fa9d2bb8b058def21b1513615d85ca',
    'live/strategy_pool/master.json': '4c7f95565b18b067b7c91295d81c5e936029b58640c92341db8dc591bff40cc8',
    'live/tui/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'live/tui/app.py': '77c8828bf5b25b9440e6c40d63b6769b10a704a39a8c0494e0a9b0f7cdb29028',
    'live/tui/board.tcss': '07f3dc9c65385415ca927fa070ef40f5e252bd0f9118c63741ab65b05b9a3af4',
    'live/tui/client.py': 'af307f8d162032fc9d35e307d70d85966328bea9be311a5af097f597536bad5d',
}





PRESERVED_FILES = (
    "strategy_pool/selection.json",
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
    uses a shared 8-slot book (long or short may occupy any slot) instead of
    the v14.9 7-short + dedicated LONG_ONLY book, so the checks describe the
    hedge book: 8 conviction slots, a shared-slot init, and no required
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
        r'layout in \("conviction", "conviction7".*?specs = \[(.*?)\]',
        base_text, re.DOTALL)
    specs = layout_match.group(1) if layout_match else ""
    rows = re.findall(
        r"\(\s*(\d+)\s*,\s*(\d+)\s*,\s*([0-9.]+)\s*,", specs)
    counts: dict[int, int] = {}
    for _slot, tier, _lev in rows:
        counts[int(tier)] = counts.get(int(tier), 0) + 1
    if len(rows) != 7:
        raise ValueError(
            f"conviction book must define 7 base slots; found {len(rows)}")
    # Pure hedge mode: the extra 8th slot must exist and must NOT remain a
    # long-only reservation. The subclass clears LONG_ONLY in
    # ``_init_shared_slots`` and overrides ``is_long_slot`` to always be False.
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
