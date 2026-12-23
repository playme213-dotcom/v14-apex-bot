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
VERSION = "v14.10.205"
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
    'VERSION': '5503c668e952435c0eb19f695a53b5beac507f07f0d24c73942c6e2194427657',
    'bot.py': 'b2b5aefb298b1a878ed8b78cc4f50ab140128a022689061802ae2a30f4a5a022',
    'cmd_close.py': '35f976fd9ed41bc7332288720000ba01a9f22dc91fe6568304eb36274b6a69a2',
    'cmd_strategies.py': 'fbe6c9c5f6dff3126810f5c0699d2bf37f226ff7234ccf62cc2734ffb78d2ad0',
    'for_improvement/slot_engine.py': 'ff8072787505e5b73e35e476290ca2e15d554df0c792ed51d4f27ee4249d8ca9',
    'live/__init__.py': '7fc9d6b7d102a560401d825d3d34f42fe905322f5136ea823e7b2cf58c561cee',
    'live/app.py': '481c620ae0e7b313c1dc205e2562d6cfe640ac02f67d2c5a6d0a89a4058398ba',
    'live/board.tcss': '95823a4b09d965f5f951b78e04aae75d3cb57205690d5d86d773e350e5cbb9bb',
    'live/bottom_detector.py': 'e0cc67ff635977fc6794563ad9ae6b68fe1ebe1b7e47615136aa374bb23e4ead',
    'live/copier_exit.py': '32c1dfe225477665a99c1a1a2f9b7c7b2961f73990636e3de038f5f22df4cd52',
    'live/copier_trading.py': '97176ee3a248c15fec2e95567a75cb154e507c0182baba5be5be61fffad556dc',
    'live/copier_wallet.py': '8add42214fa80b4a53b580c588b8ef5cea77e63e05109d73317534b44f618c1a',
    'live/follower_onboarding.py': '76a0336afafb2cad05d53aac096a533a7955520a92cb047fa223938dc4c73d59',
    'live/follower_vault.py': '7f18b2460297998b9cfb5366a1e98bd8a1922826dca9dbcfce393922cdc1bd4f',
    'live/google_drive_backup.py': 'd7cd0fecccf5fd91c3f36854b19a2ffc79436260d4a1d4bf4700945eb4de1dce',
    'live/governor.py': '85b837975c6f4164180c8369851fac152a693212207c0c0e69657167577af818',
    'live/learning.py': '7c355a95a49d25e2fb0a389effb76639cceb9e460d9cc1b2365589ce75114da5',
    'live/live_sr_detector.py': 'd06d28eff062fb16a2000d8a9ea17617c33a06e868749d67521d1ef4dd207955',
    'live/paths.py': '3a978b25dd6b66038704183f5f06e28323bc6bc1a6ce8958eee0a3f489f7dfa6',
    'live/pool/catalog.json': 'c3bd116de6701226d876bd9e42878d01637004e1c728d61609f862b253eeec27',
    'live/pool/eligibility_audit.json': 'd25cb3de783683d7f8924c816837135812e6e742c518508870d7eb4cd41efe03',
    'live/price_reaction_learner.py': 'e8839dd9b4d46e41557416d1a90781f67807c74255904c733ae4bef3cc00ebfa',
    'live/price_reaction_tracker.py': 'a3f7a188d43a0da8921616f79389cff6e80258a3499c40246dbbca020a8aa767',
    'live/qr_svg.py': '94fde891cdd10546c646cfb533a713d65b85584b7348f6da2b8225192b6b50d1',
    'live/rust_accel.py': 'f8393dc0ff5ff7e16befdefc792f55d8564b1c087d07a69fc563978cc891d517',
    'live/shadow_strategies/_sr_common.py': '789847e199447f822af76787e2bc479c47cfcb626eed96850b25f7ee267f3ad3',
    'live/shadow_strategies/_sr_entries.py': 'd9da3cd42fd16f85e8f768f13b61bcdbb89262e166219333e722cfb4eeaeb9c5',
    'live/shadow_strategies/sr_boll_15m.py': '6d77713e39f14e3c90c1c9928eb9502fdd3c6f4185fcf4934ba4e3d042de5627',
    'live/shadow_strategies/sr_boll_1h.py': '059f0347cee2ac82e4b4928dc219a401a3c558075be76c23592db32639c4a531',
    'live/shadow_strategies/sr_boll_4h.py': 'cf669fc48a58eb5e616b788d2f61232e6647c0150545d51827e28b55bd7bc31c',
    'live/shadow_strategies/sr_boll_5m.py': '48861d6435a891a1cb8aebaa199e9d4adcc96c12e9c149f3dd55f56ea8405462',
    'live/shadow_strategies/sr_donchian_1h.py': 'ee0561a8ab75c2f3366b8e0977ef624e1757271c4d9215e95a7cf28c2115e0b2',
    'live/shadow_strategies/sr_donchian_5m.py': '88e900e4b1f331bab78aa953562914e5685add20205e0b53f328decfe813f9f7',
    'live/shadow_strategies/sr_ema_15m.py': '25cf3a0b4544e460e5cd01229dc4d031ae2a2a98a33cdeb562f46d1283a280fc',
    'live/shadow_strategies/sr_ema_1h.py': 'f548f7191fc9f403fbbad638408bca4693fd149714722a34b28c5f894802e877',
    'live/shadow_strategies/sr_ema_4h.py': '05be35d3816c1f9137f1be4d2cb8a0baa3e31c11698c8715ceaa79f64c945109',
    'live/shadow_strategies/sr_orderblock_4h.py': 'b587dd0ab28c723ef37feac896c28bdfba314325b8c4bb913f48e7f5c4200766',
    'live/shadow_strategies/sr_pivot_15m.py': '66316c2111c9a67cddbe51de026fbb6bd4c8a1504b0f9e1cf207329e186760ca',
    'live/shadow_strategies/sr_pivot_1h.py': 'cf33d732fa3b35e6bc8860bf74fd74e72251dd1d8ed7b14e4ceb93eb5b9ad155',
    'live/shadow_strategies/sr_swing_4h.py': '590fe6317d48a83e972b0453b2e724e864ca2a7b808a3d5ac161ae0f30727eff',
    'live/shadow_strategies/sr_vwap_1h.py': '85bfae0cfa39796f03e3a513adb315a7d4fe4df33523579152e6eaf96958e1d1',
    'live/shadow_strategies/sr_vwap_4h.py': '969ec8c66c401cf0b5f8f77cbc3f8aa373f1dc94164c3d84e68ce3006f33b144',
    'live/slot_engine.py': '9e2f73e8d166fead15b2e6261b05b2eb2e315f40e438e1badb226f4031d4b12b',
    'live/sr_levels.py': '0003335076fede02773e00bb814d117a37ff73efcea2ff3486be090b3b9d80f5',
    'live/start.py': '9a327d9dd22c95e6a7a84bb552d02048ff6c0023c9db29def8a3e981abc6935c',
    'live/start_bot.py': 'b68bf52fde23d77dbc7c0c944115608dde1497484a99f9d72552c8e25b46b945',
    'live/strategies/_TEMPLATE.py': 'c81386acd54633eb0593296ca20a9fda8526985b8fca1a3963b206ff3cc64928',
    'live/strategies/_sr_common.py': '789847e199447f822af76787e2bc479c47cfcb626eed96850b25f7ee267f3ad3',
    'live/strategies/_sr_entries.py': 'd9da3cd42fd16f85e8f768f13b61bcdbb89262e166219333e722cfb4eeaeb9c5',
    'live/strategies/alt_rejection_short.py': 'ad0c43dc2c325e6da368821e42999cffcb240c015afb9522e5e7419c50a0105f',
    'live/strategies/bb_upper_reject.py': '567834238638011432b1417a6c4831d6990627c5860e96c56c45612dd461fde3',
    'live/strategies/carter_sqz.py': '6540e9699e39a5e6321c658f76a51d361b0ed7148d85b7d13f7962b7423b0ccb',
    'live/strategies/cvd_accel_sniper.py': 'ccbae213a32140f5959a51c13ba9675ac678e377ffd60bb7579ed58111a57345',
    'live/strategies/donchian_fail.py': '83d5b626716db930846db8c520fcdf45f96b0ee7785de86a2bc90685cd83f881',
    'live/strategies/ft_stoch.py': '9ca650d93b955889a9808fef8b0fa55cbc8a5c2570b06cbb7324caa72cdd5501',
    'live/strategies/hilbert_crest.py': '03bd0c0dfea5dc027aeb5777e066e8a31dccde58b858dd844a1c4249b2467b7c',
    'live/strategies/kdj_peak_exhaustion.py': 'db321d00c84b6873cd3205bed317a68a11704cbd82bb802a7b977e40ab571751',
    'live/strategies/mom_ppo.py': '655be83c0e43f14ce308e00a84f16e1a27a2843dc67d5615c2351ad741009e6b',
    'live/strategies/obi_round_1.py': '2f09e490906af5d50294ab786d3bf238b4d798b641d684341d452c75ccd322b1',
    'live/strategies/obi_round_25.py': '580b66e3aba99bf87bde92117a6463184e9518d3debb3102c00d0f8dfe1502fb',
    'live/strategies/price_reaction.py': '00e57c4716a94cf60bf85e9d9faf4d88e2ef37ec762107a28e981aa444622d99',
    'live/strategies/prop_vwas.py': 'ce70c7de0f1b280fcbb83cc63795ba666ae91aa6e32d2dbe99b977e1b3dead24',
    'live/strategies/taker_delta_burst.py': '88330f3fe94491dc58da3779fecf8ea0ebdb0f16913843302408c0f92d2973ea',
    'live/strategies/trend_kst.py': 'b315657bed86e43735b38b15b6a50af743b3fe4f06d512950747bd01b5cb25a1',
    'live/strategy_api.py': '4fd9163027f50c73d2974ebdfee2e6f1ddb325dde3abdc1ee36ed1cc7491fade',
    'live/strategy_loader.py': '9e4e822bc028438adfdb4dcc29bdda2988b498580b78313746b352331c78f84f',
    'live/strategy_pool.py': 'b31ef80aa2e3ab4477e563cd5a67044f2e06f0603fe154f7c2088889376921c4',
    'live/strategy_pool/catalog.json': 'd5c32304d78a487011268f77fe105130d944c3b5acfd7aa8842bf9acf7ffb992',
    'live/strategy_pool/governor_priors.json': 'd7692951828b13c4f5a9726aeb2b384244fa9d2bb8b058def21b1513615d85ca',
    'live/strategy_pool/master.json': '4c7f95565b18b067b7c91295d81c5e936029b58640c92341db8dc591bff40cc8',
    'live/strategy_pool/sub_market_priors.json': '4ba33ea1da34d349d02acdbd0eab0837d50956ad03de215f4286fd36bddfb936',
    'live/sub_market_training.py': '23820ed47132785d6a90e05f5da9a830bba10f68cbb8606640ccedce87b1c1fa',
    'live/telegram_alerts.py': '1810656bca89e6c4af33ca9992e2f191372aca7ca6755ebf384e4332ff6ca008',
    'live/telegram_bot.py': '25f4a335098a4a4e0be6f71385244b3ab302216cee62de3f87e05f710498c110',
    'live/timeframe_features.py': '9f10e43e545608ae4f1fdbe1d02b337bf598b75560ea286ca3be61fb21164ca3',
    'live/tron_payments.py': 'fa401d2afe91e17e5c0cc02dfaeaef71c7374c91ad24e36e3c822e3cd406b8ce',
    'live/tui/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'live/tui/app.py': '01732e8e2859ac8b8457f1744202abe57631d9968e7e72d075358af617bde93e',
    'live/tui/board.tcss': 'f63b2a8826202c099195ac57fa5554f35176e4b095a4506ed6f72979996dc61f',
    'live/tui/client.py': '4ffc3d30c16ce73a6a80dda59b85d24526efaaa725a7cf0abbd5e628c1aaf5e9',
    'live/version.md': '6b4f2c74bee0c216b685388dfc9c455d1a9748f087c06e5a36ee8c01d175db25',
    'requirements-rust.txt': '194b086e85e754a70cce4e180a83fc94d979a9c2e76149e2dfcb4e77ecd9b774',
    'requirements-tui.txt': 'c5c742491543e26250221ef40f4474edd5367641f61a22d61f25341e4d5a08f7',
    'rust/v14_core/Cargo.lock': 'e7a79df89ad87acffa43a576d4bc2f7154d302ecd62a514af74a39607b4f79b6',
    'rust/v14_core/Cargo.toml': '66e8c5884eb2b108f5d6f0a69f1e2dbec599e2efdbaadc921b0dd53c777e48d0',
    'rust/v14_core/src/lib.rs': 'fce6fca7033a7e2b004ceed74d458f9463ec0e1e6802e6ad3f63b76aa9326cdd',
    'scripts/build_rust_core.sh': '848dd3f9429040b41664131c2ea0d87f1b44b2c101be34be524902bd30c1e37d',
    'sim/feature_cache.py': 'b9b8750abdc799d4384f6314a8f431e2daa3a31fac979b7e72e48d29d38499ac',
    'sim/replay_market.py': '98dad32100c41a565a4845c80bc4269ff47a5005a0574e7ac48f569b5850369a',
    'slot_engine.py': '5a5069c7ce5b0372c6038498f1bf970fa895b44babfd81f69f4a229d650edd73',
    'start_bot.py': '54dcadbfce0c2da4188efce91e2f4aceea869341a169c3894dde6d64e32bc3d5',
    'strategy_pool/catalog.json': 'd5c32304d78a487011268f77fe105130d944c3b5acfd7aa8842bf9acf7ffb992',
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
    """Check the v14.10 compact pure-hedge slot book and strategy cap.

    The updater runs inside the bot interpreter, so importing the deployed
    engine could load the old module still resident in memory. Parse the new
    files instead and fail the release if a structural rule drifted. v14.10.174
    uses a compact shared 3-slot book (long or short may occupy any slot) with
    equal 1/3 margin budgets and Governor-capped leverage, so the checks
    describe that hedge book plus the shared-slot init and strategy cap.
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

    if 'default_layout = "governor3" if CONVICTION_ROUTING' not in base_text:
        raise ValueError("default slot layout must be the compact governor3 book")
    layout_match = re.search(
        r'elif per_slot_budget_layout:.*?specs = \[(.*?)\]',
        base_text, re.DOTALL)
    specs = layout_match.group(1) if layout_match else ""
    rows = re.findall(
        r'\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(gov_ceil|[0-9.]+)\s*,\s*'
        r'([^,]+?)\s*,\s*"([A-Z_]+)"\s*\)', specs)
    if len(rows) != 3:
        raise ValueError(
            f"compact governor book must define 3 base slots; found {len(rows)}")
    convictions = {row[4] for row in rows}
    if convictions != {"HIGH", "NORMAL", "RISKY"}:
        raise ValueError(
            "compact governor book must define HIGH/NORMAL/RISKY slots; "
            f"{sorted(convictions)}")
    counts: dict[int, int] = {}
    budgets: list[float] = []
    for _slot, tier, _lev, budget_expr, _conv in rows:
        counts[int(tier)] = counts.get(int(tier), 0) + 1
        text = budget_expr.strip()
        if "/" in text:
            num, den = text.split("/", 1)
            value = float(num.strip()) / float(den.strip())
        else:
            value = float(text)
        budgets.append(value)
    if any(abs(value - 1.0 / 3.0) > 1e-6 for value in budgets):
        raise ValueError(
            f"per-slot budget must be 1/3 of the main book; {budgets}")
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
            "shared_slots": True, "tier_counts": counts,
            "slot_classes": sorted(convictions)}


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
