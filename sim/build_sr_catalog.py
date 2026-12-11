"""Build the v14.10 S/R strategy catalog from beta/strategies + trade_data.

The catalog is derived from the same META objects the engine loads, then
enriched with measured one-year replay metrics (n, WR, PF, DD, return) from
the canonical trade_data.csv. Runtime state is never read from the live tree.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from beta.strategy_loader import discover_strategies  # noqa: E402

SOURCE_BASE = ("https://raw.githubusercontent.com/playme213-dotcom/"
               "v14-apex-bot/main/pool/strategies/")


def _f(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def load_rows(paths):
    rows = {}
    for path in paths:
        if not path.exists():
            continue
        with path.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                sig = (str(row.get("mode") or ""), str(row.get("strategy") or ""),
                       str(row.get("side") or ""), str(row.get("timeframe") or ""),
                       str(row.get("sr_level") or ""), str(row.get("entry_ts") or ""),
                       str(row.get("entry_price") or ""))
                rows[sig] = row
    return list(rows.values())


def strategy_metrics(rows, equity: float = 220.0):
    by = defaultdict(list)
    for row in rows:
        by[str(row.get("strategy") or "")].append(row)
    out = {}
    for key, trades in by.items():
        trades.sort(key=lambda r: _f(r.get("entry_ts")))
        pnl = [_f(r.get("pnl_usd")) for r in trades]
        wins = sum(1 for value in pnl if value > 0)
        gross_win = sum(value for value in pnl if value > 0)
        gross_loss = abs(sum(value for value in pnl if value < 0))
        cum = peak = max_dd = 0.0
        for value in pnl:
            cum += value
            peak = max(peak, cum)
            max_dd = max(max_dd, peak - cum)
        out[key] = {
            "trades": len(trades),
            "annual_trades": len(trades),
            "win_rate_pct": round(100.0 * wins / len(trades), 2) if trades else 0.0,
            "avg_r": round(sum(_f(r.get("reward_r")) for r in trades) / len(trades), 4) if trades else 0.0,
            "profit_factor": round(gross_win / gross_loss, 3) if gross_loss > 0 else None,
            "return_pct": round(100.0 * sum(pnl) / equity, 2) if equity else 0.0,
            "max_drawdown_pct": round(100.0 * max_dd / equity, 2) if equity else 0.0,
        }
    return out


def build(strategy_dir: Path, data_paths, equity: float):
    strategies = discover_strategies(strategy_dir)
    rows = load_rows(data_paths)
    metrics = strategy_metrics(rows, equity)
    entries = []
    for key, plugin in sorted(strategies.items()):
        meta = plugin.META
        m = metrics.get(key, {})
        validation = {
            "source": "beta/trade_data.csv (v14.10 Governor replay, live+shadow cleaned)",
            "period": "1 year (4 x 91-day chunks, full SOL 1m CSV)",
            "trades": m.get("trades"),
            "annual_trades": m.get("annual_trades"),
            "win_rate_pct": m.get("win_rate_pct"),
            "isolated_win_rate_pct": m.get("win_rate_pct"),
            "isolated_annual_trades": m.get("annual_trades"),
            "isolated_trades": m.get("trades"),
            "isolated_profit_factor": m.get("profit_factor"),
            "isolated_max_drawdown_pct": m.get("max_drawdown_pct"),
            "max_drawdown_pct": m.get("max_drawdown_pct"),
            "isolated_return_pct": m.get("return_pct"),
            "avg_r": m.get("avg_r"),
        }
        entries.append({
            "key": key,
            "name": meta.name,
            "file": Path(plugin._source_file).name,
            "tier": meta.tier,
            "tier_label": f"{meta.tier}x",
            "weight": meta.weight,
            "description": meta.description,
            "source_url": SOURCE_BASE + Path(plugin._source_file).name,
            "validation": validation,
            "timeframe": meta.timeframe,
            "tp1_r": meta.tp1_r,
            "tp2_r": meta.tp2_r,
        })
    return {
        "schema": "vultr.strategy_pool.v1",
        "git_folder": "pool/strategies",
        "updated_at": "2026-12-11",
        "notes": ("v14.10 S/R-only catalog. Fifteen timeframe-locked support/"
                  "resistance strategies, each able to fire all five entry types "
                  "long and short. Metrics measured from the Governor replay "
                  "journal (live+shadow, noise-cleaned, 10k-row quality cap)."),
        "strategies": entries,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy-dir", default=str(ROOT / "beta" / "strategies"))
    ap.add_argument("--data", action="append", default=[])
    ap.add_argument("--equity", type=float, default=220.0)
    ap.add_argument("--out", action="append", default=[])
    args = ap.parse_args()
    data = [Path(p) for p in args.data] or [ROOT / "beta" / "trade_data.csv"]
    payload = build(Path(args.strategy_dir), data, args.equity)
    targets = [Path(p) for p in args.out] or [ROOT / "beta" / "pool" / "catalog.json"]
    text = json.dumps(payload, indent=2) + "\n"
    for target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"wrote {target} ({len(payload['strategies'])} strategies)")


if __name__ == "__main__":
    main()
