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
VERSION = "v14.10.5"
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
    'VERSION': 'fbaaba00a1b86ba820e7ef8c732c87c92c5415cd78eea3a1558b422064fc6c74',
    'bot.py': 'b2b5aefb298b1a878ed8b78cc4f50ab140128a022689061802ae2a30f4a5a022',
    'cmd_close.py': '35f976fd9ed41bc7332288720000ba01a9f22dc91fe6568304eb36274b6a69a2',
    'cmd_strategies.py': 'fbe6c9c5f6dff3126810f5c0699d2bf37f226ff7234ccf62cc2734ffb78d2ad0',
    'for_improvement/AGENTS.md': '15807b9fb7164e5928b5997a2cb7be61759884f7ac954bae981d7462fd0d0aa7',
    'for_improvement/slot_engine.py': '45b4e15dde239748babb08361179128d81cbcff2238f7e281085ebe79e0335f2',
    'live/__init__.py': '7fc9d6b7d102a560401d825d3d34f42fe905322f5136ea823e7b2cf58c561cee',
    'live/app.py': '2f5bf4ee49587b882de85fdcc51f5d2d9c19c6105d169924464a6c97e3b3f894',
    'live/board.tcss': 'fc02b72af9a8323e5b2522f1af4d94cf9215a4e376bd0c6177807befb11bc42e',
    'live/governor.py': '7ca379cd32bbfa7ed9af4bf710b8a20f291825726cfc88f77300078a7a42ef22',
    'live/learning.py': '82fa18c63b8f357b8dc3f0f475bd837596d6cc26c10c63b9ec9c923d26b00c17',
    'live/paths.py': '689d11954e8516112863e4a9273ae5cb0ba55b5fea914d399d80438e2b5483a0',
    'live/pool/candidates/bb_upper_reject.py': 'a42777eb7ee7998cefd9f7ff08a9ed3001c0f343ec9816cf0a1bc9f7c0c73668',
    'live/pool/candidates/donchian_fail.py': '0b33d8b7f9584ad9c5986bc4636c89ff744c9a275a899558da14a492eed82709',
    'live/pool/candidates/mfi_exhaust.py': 'd58b8fe394367be3925cb249f25cd8bec310c9a6de016c5e77a0987dee3e77ad',
    'live/pool/candidates/vol_spike_fade.py': '2bf86222147f10f7e7dc293a4d8da08b5e70f3bd534aae6bbac9f4f515069a30',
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
    'live/slot_engine.py': '19cc854ba16da852f464a13e2cd3ddc18d1a845b29055f886137f696bdc9e21b',
    'live/sr_levels.py': '014e32e3d2b44451b536f519aa917d9b995c9bcd4d8eeb87ac4532c5a18a6459',
    'live/start.py': '511e4f5e00b8afac349a30aa83f605a8b2dc1e93ad7aed1feb069e13742affee',
    'live/start_bot.py': 'f2fa02a2e81829b512bc31e44ca386ee5f1e5d0d28f30258028d1518eb79ba6a',
    'live/strategies/_TEMPLATE.py': 'c81386acd54633eb0593296ca20a9fda8526985b8fca1a3963b206ff3cc64928',
    'live/strategies/_sr_common.py': 'b11f53f9ce0801b72a413d6c89ccf9ea6ad1c1aef6dd7b5a9d6d731cdddd2e79',
    'live/strategies/carter_sqz.py': '6540e9699e39a5e6321c658f76a51d361b0ed7148d85b7d13f7962b7423b0ccb',
    'live/strategies/cmo_sniper.py': '7a23545188f8a3259876457acfcd66f8bd350bd77b9836a8d95a0e0069b2d73e',
    'live/strategies/cmo_volband.py': '23ae640673c312ee62ea80801a646bdce74e6d31633610d1bde181acba5965cb',
    'live/strategies/cvd_accel_sniper.py': 'b773d9e1c2d465bf29909cf0374fb965f98394fe0801415b5e660930c9e0a07a',
    'live/strategies/cycle_dpo.py': 'bfb64b86d7014e98eca502daa3ac5bc5a210b14b6bab0222db670e80b66ac5f4',
    'live/strategies/donchian_fail.py': '42f466b9851d8b6a7e7a5dc2b0e332cdb5ec12df264cdcfeb3ca09f4314cc544',
    'live/strategies/elder_ray.py': '5f45764712bb9420b4285fb3156ed77524e3a8516c871206b7039b6c3a8204d3',
    'live/strategies/ft_sniper.py': '42f46ee1f023900aa91f00e7cbe33eb201276d3508a4b00e38f7ac69fd56016b',
    'live/strategies/ft_stoch.py': '9ca650d93b955889a9808fef8b0fa55cbc8a5c2570b06cbb7324caa72cdd5501',
    'live/strategies/hybrid_cmo_ribbon.py': 'ed54a7db430a3930575da1772799aa8e4d03a554c24993596f32832a9d086206',
    'live/strategies/hybrid_wav_ribbon.py': 'f4e51df76a22ff6c243252a9c40e27039017eb7af0e0414feae216f388cd0630',
    'live/strategies/mfi_stoch.py': '4055bd20dd148b4b8edf18bad03c7128f6b1461eb80676278cdfe552c446e538',
    'live/strategies/mom_ppo.py': '655be83c0e43f14ce308e00a84f16e1a27a2843dc67d5615c2351ad741009e6b',
    'live/strategies/obi_round_1.py': '2f09e490906af5d50294ab786d3bf238b4d798b641d684341d452c75ccd322b1',
    'live/strategies/obi_round_25.py': '580b66e3aba99bf87bde92117a6463184e9518d3debb3102c00d0f8dfe1502fb',
    'live/strategies/prop_vwas.py': '2870872b8e9834ca3558b7a5a7f31a9face041ac4d60d40523c6d9b3aeaa78b6',
    'live/strategies/sr_bounce_long_1h.py': '22b9602820b35186a360e80996bc3b1c1c56fa54a0dd213a56cf065042189c5d',
    'live/strategies/sr_break_5m.py': 'dac3302f1fa3f8c0393b8cac8b1bb20c6b0066e7f33100945149b227cccfd38e',
    'live/strategies/sr_fade_1h.py': '39efc5c18e579c7e5984050978dd227295fa4064cf637535bdbff53335edb77f',
    'live/strategies/sr_level_1d.py': '4dca96751c7a91e39ea9ae407af5bbe0d62bff3ca0c5208ae386b4e71f4167fb',
    'live/strategies/sr_reject_15m.py': '4b7b780f20ddf6a99de59467f3254d7b12c5fc419788ff2cba8da048ca11b3b2',
    'live/strategies/sr_swing_4h.py': '73c4b1ff6c57b1f0d4d02fae99d5a77384ed0377539308996d4b2acbda5a0986',
    'live/strategies/taker_delta_burst.py': '4f11a358e9e9e3487187524361121bf7fe6876edcc57789fffe828d50c92ac91',
    'live/strategies/trend_kst.py': 'b315657bed86e43735b38b15b6a50af743b3fe4f06d512950747bd01b5cb25a1',
    'live/strategies/vol_spike_fade.py': '4ef4c50ffe2225de680d78bf94ec1e90225681f87e7e858b297c5bc9317b2efc',
    'live/strategy_api.py': '6c631bb9c24bc8a1890acb1439ed35766abebfef4fb3cd0b823ba783787c30fc',
    'live/strategy_loader.py': '155ac3e8890229be4523f46c817db044f5d870b22fed6246cf3ba0c147c9d80b',
    'live/strategy_pool.py': '1b5eb3e4d19269bcb065211a7d0295f4d04f78aeecedde170939faca58bec6ce',
    'live/strategy_pool/catalog.json': 'e4b4f1bb1ea53896f28cabfbed6a4334843da5a611647e3989a63b747e034168',
    'live/strategy_pool/governor_priors.json': 'af78f1386f25087dc9ca9ff91b814dafb2f023d2d235384dae0fbbdbb83fd6c3',
    'live/strategy_pool/governor_state.json': 'cef09b247a7dd44dde056697480344f753dd4d7665f9b2cb61cb854007142d7f',
    'live/strategy_pool/master.json': '4c7f95565b18b067b7c91295d81c5e936029b58640c92341db8dc591bff40cc8',
    'live/strategy_pool/selection.json': 'b93220453b35683a467bcc51e4b1816bba552d57bbd13f5e12b7a95efce20270',
    'live/tui/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'live/tui/app.py': '3ecbe481cb309f2f715a4d2ac3ddb12e6b1f0d46343dc70d8f89209f91f9e228',
    'live/tui/board.tcss': '6fd5049c1c90f26b9a197e2a71591145dff0bcb00ebd71fefc3cfe97c3a3d844',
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
    'sim/feature_cache.py': '19912da88596e0abd6779c4ec70f933bb4081962ff19084a6686bc27d452f409',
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
