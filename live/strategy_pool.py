"""Strategy-pool catalog, master sync, installation, and launch selection.

The remote master catalog is mirrored into ``pool/``. The user picks entries
from that mirror; only the selected plugin files are copied into the active
``strategies/`` folder. Launch then validates every selected key against
``strategies/`` before starting ``slot_engine.py``.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

from live.paths import REPO_ROOT, master_dir, pool_dir, strategy_dir

ROOT = REPO_ROOT
STRATEGY_DIR = strategy_dir()
POOL_DIR = pool_dir()
CATALOG_FILE = POOL_DIR / "catalog.json"
SELECTION_FILE = POOL_DIR / "selection.json"
MASTER_MANIFEST = POOL_DIR / "master.json"
MASTER_DIR = master_dir()
MASTER_STRATEGY_DIR = MASTER_DIR / "strategies"
MASTER_CATALOG = MASTER_DIR / "catalog.json"
DEFAULT_RAW_BASE = (
    "https://raw.githubusercontent.com/playme213-dotcom/v14-apex-bot/main/"
    "pool/strategies/"
)
DEFAULT_CATALOG_URL = (
    "https://raw.githubusercontent.com/playme213-dotcom/v14-apex-bot/main/"
    "strategy_pool/catalog.json"
)
KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,40}$")
FILE_RE = re.compile(r"^[A-Za-z0-9_\-]+\.py$")
MAX_ENABLED_STRATEGIES = 15
TOP_STRATEGY_LIMIT = 5
CATALOG_SORTS = {
    "w": "Win rate",
    "d": "Drawdown",
    "r": "TP2 reward/risk",
    "p": "1Y PnL%",
    "f": "1Y frequency",
}


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def load_catalog(path: Optional[Path | str] = None) -> Dict[str, Any]:
    catalog = _read_json(Path(path) if path else CATALOG_FILE, {"strategies": []})
    entries = {}
    for raw in catalog.get("strategies", []):
        key = str(raw.get("key", ""))
        if not KEY_RE.match(key):
            continue
        filename = str(raw.get("file", ""))
        if not FILE_RE.match(filename):
            continue
        entry = dict(raw)
        if entry.get("source_url"):
            entry["source_url"] = canonical_strategy_url(str(entry["source_url"]))
        entries[key] = entry
    catalog["strategies"] = list(entries.values())
    catalog["_by_key"] = entries
    return catalog


def load_master_manifest() -> Dict[str, Any]:
    manifest = _read_json(MASTER_MANIFEST, {})
    manifest.setdefault("catalog_url", os.getenv("STRATEGY_POOL_CATALOG_URL", DEFAULT_CATALOG_URL))
    manifest.setdefault("strategy_base_url", os.getenv("STRATEGY_POOL_RAW_BASE", DEFAULT_RAW_BASE))
    return manifest


def master_catalog_path() -> Path:
    """Prefer the synced mirror; fall back to the checked-in catalog."""
    return MASTER_CATALOG if MASTER_CATALOG.exists() else CATALOG_FILE


def configure_master(catalog_url: str, strategy_base_url: str) -> Path:
    """Persist the master links used by subsequent syncs."""
    if not catalog_url.strip() or not strategy_base_url.strip():
        raise ValueError("both catalog and strategy base URLs are required")
    POOL_DIR.mkdir(parents=True, exist_ok=True)
    MASTER_MANIFEST.write_text(json.dumps({
        "schema": "vultr.strategy_master.v1",
        "catalog_url": catalog_url.strip(),
        "strategy_base_url": strategy_base_url.strip(),
    }, indent=2) + "\n", encoding="utf-8")
    return MASTER_MANIFEST


def strategy_source_url(entry: Dict[str, Any]) -> str:
    source = str(entry.get("source_url", "")).strip()
    if source:
        return canonical_strategy_url(source)
    manifest = load_master_manifest()
    base = canonical_strategy_url(
        str(manifest["strategy_base_url"]).rstrip("/") + "/")
    return base + str(entry["file"])


def canonical_strategy_url(url: str) -> str:
    """Map the legacy ``main/strategies`` path to the full pool folder."""
    return url.strip().replace("/main/strategies/", "/main/pool/strategies/")


def strategy_source_urls(entry: Dict[str, Any]) -> list[str]:
    """Return the canonical download URL, then its legacy fallback if needed."""
    canonical = strategy_source_url(entry)
    legacy = canonical.replace("/main/pool/strategies/", "/main/strategies/")
    return [canonical] if legacy == canonical else [canonical, legacy]


def sort_catalog(entries: Iterable[Dict[str, Any]], sort_key: str = "",
                 meta_lookup: Optional[Any] = None) -> list[Dict[str, Any]]:
    """Sort catalog entries by WR, DD, or R/R; missing metrics go last."""
    items = list(entries)
    if sort_key not in CATALOG_SORTS:
        return items

    def metric(entry: Dict[str, Any]) -> Optional[float]:
        validation = entry.get("validation", {})
        if sort_key == "w":
            value = validation.get("isolated_win_rate_pct")
            if value is None:
                value = validation.get("win_rate_pct")
            return None if value is None else float(value)
        if sort_key == "d":
            value = validation.get("isolated_max_drawdown_pct")
            if value is None:
                value = validation.get("max_drawdown_pct")
            return None if value is None else float(value)
        if sort_key == "p":
            value = validation.get("isolated_return_pct")
            if value is None:
                value = validation.get("portfolio_pnl_usd")
            return None if value is None else float(value)
        if sort_key == "f":
            value = validation.get("isolated_annual_trades")
            if value is None:
                value = validation.get("annual_trades")
            if value is None:
                value = validation.get("trades")
            return None if value is None else float(value)
        value = entry.get("tp2_r")
        if value is None and meta_lookup is not None:
            meta = meta_lookup(str(entry.get("key", "")))
            value = getattr(meta, "tp2_r", None)
        return None if value is None else float(value)

    def key(entry: Dict[str, Any]):
        value = metric(entry)
        if value is None:
            return (1, 0.0, str(entry.get("key", "")))
        order = value if sort_key == "d" else -value  # DD ascending, others descending
        return (0, order, str(entry.get("key", "")))

    return sorted(items, key=key)


@dataclass(frozen=True)
class CatalogColumnWidths:
    number: int = 3
    marker: int = 1
    key: int = 20
    status: int = 16
    name: int = 26
    tier: int = 3
    win_rate: int = 6
    drawdown: int = 7
    frequency: int = 4
    reward: int = 15
    extra: int = 12


def catalog_row(entry: Dict[str, Any], *, number: Optional[int] = None,
                status: str = "", starred: bool = False,
                detail: Optional[Dict[str, Any]] = None,
                widths: Optional[CatalogColumnWidths] = None) -> str:
    """Render one catalog entry with stable columns.

    ANSI color codes are deliberately left out here. The caller colors whole
    rows, not individual fields, so invisible escape sequences cannot disturb
    alignment.
    """
    w = widths or CatalogColumnWidths()
    metrics = detail if detail is not None else catalog_metrics(entry)
    prefix = (f"[{number:>{w.number}d}]" if number is not None
              else " " * (w.number + 2))
    marker = "★" if starred else " "
    key = str(entry.get("key", ""))[:w.key]
    status_field = status[:w.status]
    name = str(entry.get("name", ""))[:w.name]
    tier = str(entry.get("tier_label", "?"))[:w.tier]
    win_rate = format_optional(metrics.get("win_rate"), ".1f", "%")
    drawdown = format_optional(metrics.get("drawdown"), ".2f", "%")
    annual_trades = metrics.get("annual_trades")
    frequency = "n/a" if annual_trades is None else str(int(annual_trades))
    reward = format_reward(metrics.get("tp1_r"), metrics.get("tp2_r"))
    extra = format_metrics_extra(metrics)
    return (
        f"{prefix} {marker} {key:<{w.key}} {status_field:<{w.status}} "
        f"{name:<{w.name}} {tier:>{w.tier}} "
        f"WR={win_rate:>{w.win_rate}} DD={drawdown:>{w.drawdown}} "
        f"Freq={frequency:>{w.frequency}} "
        f"R={reward:<{w.reward}} {extra:<{w.extra}}"
    ).rstrip()


def catalog_metrics(entry: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
    """Collect the display metrics for one strategy in one consistent shape."""
    validation = entry.get("validation", {})
    # Prefer the fresh isolated full-year engine run (isolated_*) over legacy
    # benchmark snapshots, so the dashboard reflects the current engine.
    win_rate = validation.get("isolated_win_rate_pct")
    if win_rate is None:
        win_rate = validation.get("win_rate_pct")
    drawdown = validation.get("isolated_max_drawdown_pct")
    if drawdown is None:
        drawdown = validation.get("max_drawdown_pct")
    tp1_r = entry.get("tp1_r", getattr(meta, "tp1_r", None))
    tp2_r = entry.get("tp2_r", getattr(meta, "tp2_r", None))
    # Frequency: prefer measured full-year trades; keep legacy annual_trades
    # as the fallback for entries that were never re-tested.
    trades = validation.get("isolated_annual_trades")
    if trades is None:
        trades = validation.get("annual_trades")
    if trades is None:
        trades = validation.get("trades")
    if trades is None:
        trades = validation.get("isolated_trades")
    return {
        "timeframe": getattr(meta, "timeframe", entry.get("timeframe", "?")),
        "win_rate": None if win_rate is None else float(win_rate),
        "drawdown": None if drawdown is None else float(drawdown),
        "tp1_r": None if tp1_r is None else float(tp1_r),
        "tp2_r": None if tp2_r is None else float(tp2_r),
        "annual_trades": None if trades is None else int(trades),
        "return_pct": validation.get("isolated_return_pct"),
        "profit_factor": validation.get("isolated_profit_factor"),
        "slots_5x": validation.get("slots_5x"),
        "slots_4x": validation.get("slots_4x"),
        "slots_3x": validation.get("slots_3x"),
        "slots_2x": validation.get("slots_2x"),
        "slots_1x": validation.get("slots_1x"),
    }


def catalog_profile_metrics(entry: Dict[str, Any], fallback: Optional[Dict[str, Any]] = None) -> Dict[str, float]:
    """Return catalog metrics suitable for initializing live strategy profiles.

    Missing benchmark values must not turn into zero drawdown. Fall back to the
    plugin defaults in that case so the dashboard never overstates safety.
    """
    metrics = catalog_metrics(entry)
    defaults = fallback or {}
    win_rate = metrics.get("win_rate")
    drawdown = metrics.get("drawdown")
    if win_rate is None:
        win_rate = float(defaults.get("win_rate", 50.0))
    if drawdown is None:
        drawdown = float(defaults.get("max_dd", 20.0))
    return {
        "win_rate": float(win_rate),
        "max_dd": float(drawdown),
        "annual_trades": metrics.get("annual_trades"),
    }


def format_optional(value: Any, precision: str = ".1f", suffix: str = "") -> str:
    if value is None:
        return "n/a"
    return f"{float(value):{precision}}{suffix}"


def format_reward(tp1_r: Any, tp2_r: Any) -> str:
    if tp1_r is None or tp2_r is None:
        return "n/a"
    return f"{float(tp1_r):g}/{float(tp2_r):g}"


def format_metrics_extra(metrics: Dict[str, Any]) -> str:
    parts = []
    if metrics.get("return_pct") is not None:
        parts.append(f"ret={float(metrics['return_pct']):+.2f}%")
    if metrics.get("profit_factor") is not None:
        parts.append(f"PF={float(metrics['profit_factor']):.3f}")
    return " ".join(parts)


def catalog_entry(key: str) -> Optional[Dict[str, Any]]:
    return load_catalog()["_by_key"].get(key)


def installed_files() -> Dict[str, Path]:
    if not STRATEGY_DIR.exists():
        return {}
    return {path.stem: path for path in sorted(STRATEGY_DIR.glob("*.py"))
            if not path.name.startswith("_") and path.name != "__init__.py"}


def installed_keys() -> list[str]:
    """Discover validated keys without trusting filenames."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from live.strategy_loader import discover_strategies
    return sorted(discover_strategies(STRATEGY_DIR))


def master_keys() -> list[str]:
    catalog = load_catalog(master_catalog_path())
    return sorted(catalog["_by_key"])


def load_selection() -> list[str]:
    raw = _read_json(SELECTION_FILE, {})
    values = raw.get("enabled", raw.get("strategies", [])) if isinstance(raw, dict) else raw
    if isinstance(values, str):
        values = values.split(",")
    return sorted({str(x).strip() for x in values or [] if str(x).strip()})


def load_shadow_only() -> list[str]:
    """Strategies that feed the shadow training book but never trade live."""
    raw = _read_json(SELECTION_FILE, {})
    values = raw.get("shadow_only", []) if isinstance(raw, dict) else []
    if isinstance(values, str):
        values = values.split(",")
    return sorted({str(x).strip() for x in values or [] if str(x).strip()})


def save_selection(keys: Iterable[str], *, all_off: bool = False) -> list[str]:
    """Persist the active set.

    An empty ``enabled`` list normally means "use every installed strategy",
    so an explicit disable-all is recorded with ``all_off`` instead.
    """
    selected = sorted({str(k).strip() for k in keys if str(k).strip()})
    if len(selected) > MAX_ENABLED_STRATEGIES:
        raise ValueError(
            f"at most {MAX_ENABLED_STRATEGIES} strategies may be enabled; "
            f"received {len(selected)}")
    POOL_DIR.mkdir(parents=True, exist_ok=True)
    payload = {"schema": "vultr.strategy_selection.v1", "enabled": selected}
    previous = _read_json(SELECTION_FILE, {})
    shadow = (previous.get("shadow_only", [])
              if isinstance(previous, dict) else [])
    if shadow:
        payload["shadow_only"] = sorted({str(x).strip()
                                         for x in shadow if str(x).strip()})
    if all_off:
        payload["all_off"] = True
    SELECTION_FILE.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return selected


def selection_is_all_off() -> bool:
    """True when the user explicitly disabled every strategy."""
    raw = _read_json(SELECTION_FILE, {})
    return bool(isinstance(raw, dict) and raw.get("all_off"))


def limit_error(enabled_count: int, adding: int = 1) -> str:
    """Return an error when enabling would exceed the live strategy cap."""
    total = int(enabled_count) + int(adding)
    if total <= MAX_ENABLED_STRATEGIES:
        return ""
    return (f"at most {MAX_ENABLED_STRATEGIES} strategies may be enabled; "
            f"currently {enabled_count}, requested total {total}")


def sanitize_selection(
    selected: Optional[Iterable[str]] = None,
) -> tuple[list[str], list[str]]:
    """Drop unavailable picks and enforce the launch limits.

    A strategy catalog can change while an operator's saved selection still
    contains strategies from an older release.  Launching with those stale
    picks used to make the supervisor restart forever.  Keep every installed
    choice, always retain the fixed-trust PRICE_REACTION signal when it is
    installed, and cap an oversized legacy selection by catalog ranking.
    """
    current = sorted(set(
        str(key).strip()
        for key in (selected if selected is not None else load_selection())
        if str(key).strip()
    ))
    if not current:
        return [], []

    installed = set(installed_keys())
    shadow_only = set(load_shadow_only())
    dropped = [
        key for key in current
        if key not in installed
        or (key in shadow_only and key != "PRICE_REACTION")
    ]
    available = [
        key for key in current
        if key in installed
        and (key not in shadow_only or key == "PRICE_REACTION")
    ]

    if not available and installed:
        live_installed = [
            key for key in installed
            if key not in shadow_only or key == "PRICE_REACTION"
        ]
        catalog = load_catalog()
        ranked = [key for key in top_strategy_keys(
            MAX_ENABLED_STRATEGIES, catalog) if key in live_installed]
        available = (ranked or sorted(live_installed))[:MAX_ENABLED_STRATEGIES]

    if "PRICE_REACTION" in installed and "PRICE_REACTION" not in available:
        available.append("PRICE_REACTION")

    if len(available) > MAX_ENABLED_STRATEGIES:
        catalog = load_catalog()
        ranked = [key for key in top_strategy_keys(
            MAX_ENABLED_STRATEGIES * 4, catalog) if key in available]
        preferred: list[str] = []
        if "PRICE_REACTION" in available:
            preferred.append("PRICE_REACTION")
        for key in ranked + sorted(available):
            if key not in preferred:
                preferred.append(key)
        kept = set(preferred[:MAX_ENABLED_STRATEGIES])
        dropped.extend(key for key in available if key not in kept)
        available = sorted(kept)
    else:
        available = sorted(available)

    if available and set(available) != set(current):
        save_selection(available)
    return available, sorted(set(dropped))


def effective_selection() -> list[str]:
    if selection_is_all_off():
        return []
    selected = load_selection()
    return selected if selected else installed_keys()


def validate_selection(selected: Optional[Iterable[str]] = None) -> tuple[bool, list[str], list[str]]:
    installed = installed_keys()
    if selected is None and selection_is_all_off():
        return False, [], ["all strategies are disabled; enable at least one to launch"]
    chosen = sorted(set(selected if selected is not None else effective_selection()))
    missing = [key for key in chosen if key not in set(installed)]
    errors = [f"selected strategy {key!r} is not installed in {STRATEGY_DIR}" for key in missing]
    if not chosen:
        errors.append("no strategy is selected")
    if len(chosen) > MAX_ENABLED_STRATEGIES:
        errors.append(
            f"at most {MAX_ENABLED_STRATEGIES} strategies may be enabled; "
            f"selected {len(chosen)}")
    return not errors, chosen, errors


def top_strategy_keys(limit: int = TOP_STRATEGY_LIMIT,
                      catalog: Optional[Dict[str, Any]] = None) -> list[str]:
    """Return the leading strategies by validated one-year portfolio PnL.

    Only entries with measured portfolio attribution are eligible. Isolated
    return, profit factor, win rate, and trade count break ties so the ranking
    stays deterministic when PnL is equal.
    """
    source = catalog or load_catalog(master_catalog_path())
    ranked = []
    for entry in source.get("strategies", []):
        validation = entry.get("validation", {})
        pnl = validation.get("portfolio_pnl_usd")
        if pnl is None:
            continue
        score = (
            float(pnl),
            float(validation.get("isolated_return_pct") or 0.0),
            float(validation.get("isolated_profit_factor") or 0.0),
            float(validation.get("isolated_win_rate_pct")
                  or validation.get("win_rate_pct") or 0.0),
            int(validation.get("isolated_trades") or validation.get("trades") or 0),
            str(entry.get("key", "")),
        )
        ranked.append((score, str(entry.get("key", ""))))
    ranked.sort(reverse=True)
    return [key for _, key in ranked[:max(0, int(limit))] if key]


def ensure_selection(limit: int = TOP_STRATEGY_LIMIT,
                     catalog: Optional[Dict[str, Any]] = None) -> list[str]:
    """Auto-activate the starred strategies when no selection is saved.

    An existing selection is always respected. When the selection file is
    empty, the top strategies by validated one-year portfolio PnL are copied
    into ``strategies/`` and saved as the active set.
    """
    current = load_selection()
    if current:
        return current
    keys = top_strategy_keys(limit, catalog)
    if not keys:
        return []
    activate_selection(keys, remove_unselected=True)
    return load_selection()


def _download_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "vultr-strategy-pool/1"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read().decode("utf-8")


def _download_strategy_text(entry: Dict[str, Any]) -> str:
    errors = []
    for url in strategy_source_urls(entry):
        try:
            return _download_text(url)
        except Exception as exc:
            errors.append(f"{url}: {exc}")
    raise OSError("; ".join(errors))


def _validate_candidate(path: Path, expected_key: str) -> None:
    from live.strategy_loader import discover_strategies
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir) / path.name
        shutil.copyfile(path, temp_path)
        found = discover_strategies(temp_dir)
    if expected_key not in found:
        raise ValueError(f"downloaded strategy does not expose key {expected_key!r}")


def install_strategy(key: str, *, force: bool = False) -> Path:
    """Copy one validated strategy from the local master pool into ``strategies/``."""
    entry = load_catalog(master_catalog_path())["_by_key"].get(key)
    if entry is None:
        raise ValueError(f"strategy {key!r} is not in the catalog")
    filename = entry["file"]
    if not FILE_RE.match(filename):
        raise ValueError(f"invalid pool filename {filename!r}")
    STRATEGY_DIR.mkdir(parents=True, exist_ok=True)
    target = STRATEGY_DIR / filename
    if target.exists() and not force:
        _validate_candidate(target, key)
        return target

    pooled = MASTER_STRATEGY_DIR / filename
    local_dir = os.getenv("STRATEGY_POOL_LOCAL_DIR", "").strip()
    if pooled.exists():
        content = pooled.read_text(encoding="utf-8")
    elif local_dir:
        source = Path(local_dir) / filename
        if not source.exists():
            source = Path(local_dir) / "strategies" / filename
        if not source.exists():
            raise FileNotFoundError(f"local pool file not found: {source}")
        content = source.read_text(encoding="utf-8")
    else:
        content = _download_strategy_text(entry)

    with tempfile.TemporaryDirectory() as temp_dir:
        candidate = Path(temp_dir) / filename
        candidate.write_text(content, encoding="utf-8")
        _validate_candidate(candidate, key)
        shutil.copyfile(candidate, target)
    return target


def install_strategies(keys: Iterable[str], *, force: bool = False) -> list[Path]:
    """Install all selected plugins; returns the copied active files."""
    paths = []
    for key in sorted(set(keys)):
        paths.append(install_strategy(key, force=force))
    return paths


def activate_selection(keys: Iterable[str], *, remove_unselected: bool = True) -> list[Path]:
    """Make ``strategies/`` contain exactly the selected plugin set.

    Copies selected files from the local master pool, validates them, writes the
    selection, and (by default) removes unselected loadable strategy files. The
    template and other underscore-prefixed support files are never removed.
    """
    selected = sorted({str(key).strip() for key in keys if str(key).strip()})
    if not selected:
        raise ValueError("selection cannot be empty")
    paths = install_strategies(selected, force=True)
    ok, validated, errors = validate_selection(selected)
    if not ok:
        raise ValueError("; ".join(errors))
    if remove_unselected:
        keep_files = {path.name for path in paths}
        for path in list(STRATEGY_DIR.glob("*.py")):
            if path.name.startswith("_") or path.name == "__init__.py":
                continue
            if path.name not in keep_files:
                path.unlink()
    save_selection(validated)
    if set(validated) != set(selected):
        raise ValueError("activated set does not match the requested selection")
    return paths


def remove_strategy(key: str) -> Optional[Path]:
    from live.strategy_loader import discover_strategies
    strategies = discover_strategies(STRATEGY_DIR) if STRATEGY_DIR.exists() else {}
    strategy = strategies.get(key)
    path = Path(strategy._source_file) if strategy is not None else None
    if path is None or not path.exists():
        return None
    path.unlink()
    save_selection([k for k in load_selection() if k != key])
    return path


def sync_master_pool(*, download_strategies: bool = True) -> dict[str, Any]:
    """Pull the master catalog and plugin files into the local ``pool/`` mirror."""
    manifest = load_master_manifest()
    catalog_url = os.getenv("STRATEGY_POOL_CATALOG_URL") or str(manifest["catalog_url"])
    strategy_base = os.getenv("STRATEGY_POOL_RAW_BASE") or str(manifest["strategy_base_url"])
    payload = _download_text(catalog_url)
    parsed = json.loads(payload)
    if not isinstance(parsed.get("strategies"), list):
        raise ValueError("remote catalog has no strategies list")
    entries = []
    for raw in parsed["strategies"]:
        if not isinstance(raw, dict):
            continue
        key = str(raw.get("key", ""))
        filename = str(raw.get("file", ""))
        if not KEY_RE.match(key) or not FILE_RE.match(filename):
            continue
        entry = dict(raw)
        entry["source_url"] = canonical_strategy_url(
            str(entry.get("source_url") or strategy_base.rstrip("/") + "/" + filename))
        entries.append(entry)
    parsed["strategies"] = entries
    MASTER_DIR.mkdir(parents=True, exist_ok=True)
    MASTER_STRATEGY_DIR.mkdir(parents=True, exist_ok=True)
    MASTER_CATALOG.write_text(json.dumps(parsed, indent=2) + "\n", encoding="utf-8")
    downloaded = []
    errors = []
    if download_strategies:
        for entry in entries:
            target = MASTER_STRATEGY_DIR / entry["file"]
            try:
                content = _download_strategy_text(entry)
                target.write_text(content, encoding="utf-8")
                _validate_candidate(target, entry["key"])
                downloaded.append(entry["key"])
            except Exception as exc:
                errors.append(f"{entry['key']}: {exc}")
    return {"catalog": len(entries), "downloaded": downloaded, "errors": errors}


def refresh_catalog_from_git() -> int:
    """Backward-compatible alias for syncing the master catalog."""
    return int(sync_master_pool(download_strategies=False)["catalog"])


def describe(key: str) -> str:
    entry = load_catalog(master_catalog_path())["_by_key"].get(key) or catalog_entry(key) or {}
    metrics = entry.get("validation", {})
    parts = [f"{key}", f"tier={entry.get('tier_label', '?')}"]
    if metrics.get("win_rate_pct") is not None:
        parts.append(f"WR={float(metrics['win_rate_pct']):.2f}%")
    if metrics.get("isolated_return_pct") is not None:
        parts.append(f"isolated={float(metrics['isolated_return_pct']):.2f}%")
        parts.append(f"PF={float(metrics.get('isolated_profit_factor', 0)):.3f}")
        parts.append(f"DD={float(metrics.get('isolated_max_drawdown_pct', 0)):.2f}%")
        parts.append(f"trades={metrics.get('isolated_trades', '?')}")
    elif metrics.get("trades") is not None:
        parts.append(f"trades={metrics['trades']}")
        if metrics.get("portfolio_pnl_usd") is not None:
            parts.append(f"poolPnL=${float(metrics['portfolio_pnl_usd']):,.2f}")
    return " | ".join(parts)


def describe_link(key: str) -> str:
    entry = load_catalog(master_catalog_path())["_by_key"].get(key) or {}
    return strategy_source_url(entry) if entry else ""
