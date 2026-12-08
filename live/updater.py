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
VERSION = "v14.9.109"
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
    'VERSION': 'eeab5642763da0b8da50e19d7a529d5b18515b3d89e39623dc447a56a072366d',
    'bot.py': '52690df3e736580744e1bd2754fc762352f0505ebb90537a4724f140b9345502',
    'cmd_close.py': '35f976fd9ed41bc7332288720000ba01a9f22dc91fe6568304eb36274b6a69a2',
    'cmd_strategies.py': 'fbe6c9c5f6dff3126810f5c0699d2bf37f226ff7234ccf62cc2734ffb78d2ad0',
    'for_improvement/slot_engine.py': 'bbca339b2ee046a0815a28c30acb7dc45d96f7c1452701d0c4f6885f6c4634a2',
    'live/__init__.py': '7fc9d6b7d102a560401d825d3d34f42fe905322f5136ea823e7b2cf58c561cee',
    'live/paths.py': '29d05a23e2942ab0ce39b8f10ce63890ac29805c685040a6008efc3fa8a56120',
    'live/pool/candidates/mfi_exhaust.py': 'd58b8fe394367be3925cb249f25cd8bec310c9a6de016c5e77a0987dee3e77ad',
    'live/pool/catalog.json': 'e4b4f1bb1ea53896f28cabfbed6a4334843da5a611647e3989a63b747e034168',
    'live/pool/eligibility_audit.json': 'd25cb3de783683d7f8924c816837135812e6e742c518508870d7eb4cd41efe03',
    'live/pool/strategies/apex_conf.py': 'cf8fbf314606be3019f4a18b1f3f2c8fb9992dd0744c7d68561813610ee32ab6',
    'live/pool/strategies/bb_upper_reject.py': '567834238638011432b1417a6c4831d6990627c5860e96c56c45612dd461fde3',
    'live/pool/strategies/carter_sqz.py': '6540e9699e39a5e6321c658f76a51d361b0ed7148d85b7d13f7962b7423b0ccb',
    'live/pool/strategies/cmo_sniper.py': '7a23545188f8a3259876457acfcd66f8bd350bd77b9836a8d95a0e0069b2d73e',
    'live/pool/strategies/cmo_volband.py': '23ae640673c312ee62ea80801a646bdce74e6d31633610d1bde181acba5965cb',
    'live/pool/strategies/cvd_accel_sniper.py': 'b773d9e1c2d465bf29909cf0374fb965f98394fe0801415b5e660930c9e0a07a',
    'live/pool/strategies/cycle_dpo.py': 'bfb64b86d7014e98eca502daa3ac5bc5a210b14b6bab0222db670e80b66ac5f4',
    'live/pool/strategies/donchian_fail.py': '42f466b9851d8b6a7e7a5dc2b0e332cdb5ec12df264cdcfeb3ca09f4314cc544',
    'live/pool/strategies/elder_ray.py': '5f45764712bb9420b4285fb3156ed77524e3a8516c871206b7039b6c3a8204d3',
    'live/pool/strategies/fractal_wav.py': '3a886cf5a4afaadf1d8f1f09ff16af99306450a569530672814f2e0e30e53e44',
    'live/pool/strategies/ft_sniper.py': '42f46ee1f023900aa91f00e7cbe33eb201276d3508a4b00e38f7ac69fd56016b',
    'live/pool/strategies/ft_stoch.py': '9ca650d93b955889a9808fef8b0fa55cbc8a5c2570b06cbb7324caa72cdd5501',
    'live/pool/strategies/global_cvd.py': '78b201da003469ba8498255814deff09ef26efbc227d283939b3a43f1f7c7677',
    'live/pool/strategies/hilbert_crest.py': '03bd0c0dfea5dc027aeb5777e066e8a31dccde58b858dd844a1c4249b2467b7c',
    'live/pool/strategies/hybrid_cmo_ribbon.py': 'ed54a7db430a3930575da1772799aa8e4d03a554c24993596f32832a9d086206',
    'live/pool/strategies/hybrid_wav_ribbon.py': 'f4e51df76a22ff6c243252a9c40e27039017eb7af0e0414feae216f388cd0630',
    'live/pool/strategies/mfi_stoch.py': '4055bd20dd148b4b8edf18bad03c7128f6b1461eb80676278cdfe552c446e538',
    'live/pool/strategies/mom_ppo.py': '655be83c0e43f14ce308e00a84f16e1a27a2843dc67d5615c2351ad741009e6b',
    'live/pool/strategies/obi_round_1.py': '2f09e490906af5d50294ab786d3bf238b4d798b641d684341d452c75ccd322b1',
    'live/pool/strategies/obi_round_25.py': '580b66e3aba99bf87bde92117a6463184e9518d3debb3102c00d0f8dfe1502fb',
    'live/pool/strategies/prop_vwas.py': '2870872b8e9834ca3558b7a5a7f31a9face041ac4d60d40523c6d9b3aeaa78b6',
    'live/pool/strategies/taker_delta_burst.py': '4f11a358e9e9e3487187524361121bf7fe6876edcc57789fffe828d50c92ac91',
    'live/pool/strategies/trend_kst.py': 'b315657bed86e43735b38b15b6a50af743b3fe4f06d512950747bd01b5cb25a1',
    'live/pool/strategies/vol_spike_fade.py': '4ef4c50ffe2225de680d78bf94ec1e90225681f87e7e858b297c5bc9317b2efc',
    'live/pool/strategies/wavelet_osc.py': 'dae18ab6a2a86022656684e66a185ef566efdb070e1a335529596161f24f75d6',
    'live/slot_engine.py': '416e48ca06bdd7a385c6c9c4087d43b1eb0844503ecca7b4170d6ee787c0cf9d',
    'live/start.py': 'e72f38a31303eb46f506a0139242f64f14d8f1e0d9396960fc098088a8a54216',
    'live/start_bot.py': 'f2fa02a2e81829b512bc31e44ca386ee5f1e5d0d28f30258028d1518eb79ba6a',
    'live/strategies/_TEMPLATE.py': 'c81386acd54633eb0593296ca20a9fda8526985b8fca1a3963b206ff3cc64928',
    'live/strategies/carter_sqz.py': '6540e9699e39a5e6321c658f76a51d361b0ed7148d85b7d13f7962b7423b0ccb',
    'live/strategies/cvd_accel_sniper.py': 'b773d9e1c2d465bf29909cf0374fb965f98394fe0801415b5e660930c9e0a07a',
    'live/strategies/cycle_dpo.py': 'bfb64b86d7014e98eca502daa3ac5bc5a210b14b6bab0222db670e80b66ac5f4',
    'live/strategies/donchian_fail.py': '42f466b9851d8b6a7e7a5dc2b0e332cdb5ec12df264cdcfeb3ca09f4314cc544',
    'live/strategies/elder_ray.py': '5f45764712bb9420b4285fb3156ed77524e3a8516c871206b7039b6c3a8204d3',
    'live/strategies/mom_ppo.py': '655be83c0e43f14ce308e00a84f16e1a27a2843dc67d5615c2351ad741009e6b',
    'live/strategies/obi_round_1.py': '2f09e490906af5d50294ab786d3bf238b4d798b641d684341d452c75ccd322b1',
    'live/strategies/prop_vwas.py': '2870872b8e9834ca3558b7a5a7f31a9face041ac4d60d40523c6d9b3aeaa78b6',
    'live/strategies/taker_delta_burst.py': '4f11a358e9e9e3487187524361121bf7fe6876edcc57789fffe828d50c92ac91',
    'live/strategies/trend_kst.py': 'b315657bed86e43735b38b15b6a50af743b3fe4f06d512950747bd01b5cb25a1',
    'live/strategies/vol_spike_fade.py': '4ef4c50ffe2225de680d78bf94ec1e90225681f87e7e858b297c5bc9317b2efc',
    'live/strategy_api.py': '10ef1c37e50a103bb49e57d4ca4aadafd240485450f97aa1f94492701b249c7c',
    'live/strategy_loader.py': '155ac3e8890229be4523f46c817db044f5d870b22fed6246cf3ba0c147c9d80b',
    'live/strategy_pool.py': '1b5eb3e4d19269bcb065211a7d0295f4d04f78aeecedde170939faca58bec6ce',
    'live/strategy_pool/catalog.json': 'e4b4f1bb1ea53896f28cabfbed6a4334843da5a611647e3989a63b747e034168',
    'live/strategy_pool/master.json': '4c7f95565b18b067b7c91295d81c5e936029b58640c92341db8dc591bff40cc8',
    'live/tui/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'live/tui/app.py': '4749102b19098c8049754d3b39afb436b7a4b5cd03c896fe255b3b597313b5dc',
    'live/tui/board.tcss': '1476f466eb3dcdaa496114023efbe64b0accc54dfefee09a39949daac261c773',
    'live/tui/client.py': 'af307f8d162032fc9d35e307d70d85966328bea9be311a5af097f597536bad5d',
    'live/version.md': '484da5744185d458fdec5c731f6cf328d96da6d60448c5f01f930d247e06b697',
    'pool/candidates/mfi_exhaust.py': 'd58b8fe394367be3925cb249f25cd8bec310c9a6de016c5e77a0987dee3e77ad',
    'pool/catalog.json': 'e4b4f1bb1ea53896f28cabfbed6a4334843da5a611647e3989a63b747e034168',
    'pool/eligibility_audit.json': 'd25cb3de783683d7f8924c816837135812e6e742c518508870d7eb4cd41efe03',
    'pool/strategies/apex_conf.py': 'cf8fbf314606be3019f4a18b1f3f2c8fb9992dd0744c7d68561813610ee32ab6',
    'pool/strategies/bb_upper_reject.py': '567834238638011432b1417a6c4831d6990627c5860e96c56c45612dd461fde3',
    'pool/strategies/carter_sqz.py': '6540e9699e39a5e6321c658f76a51d361b0ed7148d85b7d13f7962b7423b0ccb',
    'pool/strategies/cmo_sniper.py': '7a23545188f8a3259876457acfcd66f8bd350bd77b9836a8d95a0e0069b2d73e',
    'pool/strategies/cmo_volband.py': '23ae640673c312ee62ea80801a646bdce74e6d31633610d1bde181acba5965cb',
    'pool/strategies/cvd_accel_sniper.py': 'b773d9e1c2d465bf29909cf0374fb965f98394fe0801415b5e660930c9e0a07a',
    'pool/strategies/cycle_dpo.py': 'bfb64b86d7014e98eca502daa3ac5bc5a210b14b6bab0222db670e80b66ac5f4',
    'pool/strategies/donchian_fail.py': '42f466b9851d8b6a7e7a5dc2b0e332cdb5ec12df264cdcfeb3ca09f4314cc544',
    'pool/strategies/elder_ray.py': '5f45764712bb9420b4285fb3156ed77524e3a8516c871206b7039b6c3a8204d3',
    'pool/strategies/fractal_wav.py': '3a886cf5a4afaadf1d8f1f09ff16af99306450a569530672814f2e0e30e53e44',
    'pool/strategies/ft_sniper.py': '42f46ee1f023900aa91f00e7cbe33eb201276d3508a4b00e38f7ac69fd56016b',
    'pool/strategies/ft_stoch.py': '9ca650d93b955889a9808fef8b0fa55cbc8a5c2570b06cbb7324caa72cdd5501',
    'pool/strategies/global_cvd.py': '78b201da003469ba8498255814deff09ef26efbc227d283939b3a43f1f7c7677',
    'pool/strategies/hilbert_crest.py': '03bd0c0dfea5dc027aeb5777e066e8a31dccde58b858dd844a1c4249b2467b7c',
    'pool/strategies/hybrid_cmo_ribbon.py': 'ed54a7db430a3930575da1772799aa8e4d03a554c24993596f32832a9d086206',
    'pool/strategies/hybrid_wav_ribbon.py': 'f4e51df76a22ff6c243252a9c40e27039017eb7af0e0414feae216f388cd0630',
    'pool/strategies/mfi_stoch.py': '4055bd20dd148b4b8edf18bad03c7128f6b1461eb80676278cdfe552c446e538',
    'pool/strategies/mom_ppo.py': '655be83c0e43f14ce308e00a84f16e1a27a2843dc67d5615c2351ad741009e6b',
    'pool/strategies/obi_round_1.py': '2f09e490906af5d50294ab786d3bf238b4d798b641d684341d452c75ccd322b1',
    'pool/strategies/obi_round_25.py': '580b66e3aba99bf87bde92117a6463184e9518d3debb3102c00d0f8dfe1502fb',
    'pool/strategies/prop_vwas.py': '2870872b8e9834ca3558b7a5a7f31a9face041ac4d60d40523c6d9b3aeaa78b6',
    'pool/strategies/taker_delta_burst.py': '4f11a358e9e9e3487187524361121bf7fe6876edcc57789fffe828d50c92ac91',
    'pool/strategies/trend_kst.py': 'b315657bed86e43735b38b15b6a50af743b3fe4f06d512950747bd01b5cb25a1',
    'pool/strategies/vol_spike_fade.py': '4ef4c50ffe2225de680d78bf94ec1e90225681f87e7e858b297c5bc9317b2efc',
    'pool/strategies/wavelet_osc.py': 'dae18ab6a2a86022656684e66a185ef566efdb070e1a335529596161f24f75d6',
    'requirements-tui.txt': 'c5c742491543e26250221ef40f4474edd5367641f61a22d61f25341e4d5a08f7',
    'sim/feature_cache.py': '380a975a46f0f0a957500d8b843bbad06842e44f9d6949891968f60ad345cd91',
    'sim/replay_market.py': '98dad32100c41a565a4845c80bc4269ff47a5005a0574e7ac48f569b5850369a',
    'slot_engine.py': '5a5069c7ce5b0372c6038498f1bf970fa895b44babfd81f69f4a229d650edd73',
    'start_bot.py': '2344e8a0791891ad2cb06bf21e0e1c1b590f4d46300f7c02d3c4951b20bc6d30',
    'strategy_pool/catalog.json': 'e4b4f1bb1ea53896f28cabfbed6a4334843da5a611647e3989a63b747e034168',
    'strategy_pool/master.json': '4c7f95565b18b067b7c91295d81c5e936029b58640c92341db8dc591bff40cc8',
    'v14_board.py': 'd0938a83d786132236b986d7823c1585daabfff3e1eeb2d30c29b3eada7b546d',

}

PRESERVED_FILES = (
    "strategy_pool/selection.json",
    "live/strategy_pool/selection.json",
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
    """Check the slot book and strategy cap without importing live state.

    The updater runs inside the bot interpreter, so importing the deployed
    engine could load the old module still resident in memory. Parse the new
    files instead and fail the release if either operational rule drifted.
    ``overlay`` points at staged release files; any file absent there falls back
    to the current target. This lets the updater validate a candidate release
    before replacing a single live file.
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
    expected = {1: 1, 2: 1, 3: 1, 4: 2, 5: 2}
    if len(rows) != 7 or counts != expected:
        raise ValueError(
            f"slot book must be 7 shorts with tiers {expected}; "
            f"found {len(rows)} shorts and {counts}")
    if 'LONG_ONLY' not in base_text:
        raise ValueError("dedicated long slot is missing")

    budget_values = {}
    for tier, env_name, default in (
            (1, "TIER_5X_BUDGET_PCT", "30.0"),
            (2, "TIER_4X_BUDGET_PCT", "25.0"),
            (3, "TIER_3X_BUDGET_PCT", "20.0"),
            (4, "TIER_2X_BUDGET_PCT", "15.0"),
            (5, "TIER_1X_BUDGET_PCT", "10.0")):
        match = re.search(
            rf'{env_name}"\s*,\s*"([0-9.]+)"', base_text)
        value = float(match.group(1)) if match else -1.0
        if value != float(default):
            raise ValueError(
                f"tier {tier} budget must be {default}%, found "
                f"{value if value >= 0 else 'missing'}")
        budget_values[tier] = value
    return {"strategy_cap": cap, "short_slots": len(rows),
            "long_slots": 1, "tier_counts": counts,
            "tier_budgets": budget_values}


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
