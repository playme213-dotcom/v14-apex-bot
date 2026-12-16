"""StrategyAgent: study realised strategy/governor evidence for profitability.

It reads the newest offline backtest summaries plus the live strategy selection
and governor priors, then scores strategies against the company eligibility
law (>=20 trades, return > 0, WR >= 60%, PF >= 1.30, max DD <= 15%). The output
is an advisory study written to ``sim/results/strategy_study_latest.json``.
"""
from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from typing import Any

from .base import Agent, AgentResult

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "sim" / "results"
POOL = ROOT / "live" / "strategy_pool"
STUDY = RESULTS / "strategy_study_latest.json"
TRADE_DATA = ROOT / "beta" / "trade_data.csv"
EPSILON = 1e-9


def _as_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def strategy_ledger(path: Path | None = None,
                     run_id: str | None = None) -> list[dict[str, Any]]:
    """Return per-strategy realised ledger economics for a chosen run.

    Reads ``beta/trade_data.csv`` (when present), keeps the requested run_id
    (or the run with the newest timestamp), and aggregates each strategy's
    trades, net PnL, fees, win rate, losing trades and max drawdown.
    Read-only/advisory: it never touches selection or trading.
    Sorted worst net PnL first so cuts/promotions are evidence-based.
    """
    csv_path = Path(path) if path is not None else TRADE_DATA
    try:
        with csv_path.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
    except (OSError, ValueError, KeyError):
        return []

    run_ts: dict[str, float] = {}
    for row in rows:
        rid = (row.get("run_id") or "").strip()
        if not rid:
            continue
        ts = _as_float(row.get("timestamp"))
        if rid not in run_ts or ts > run_ts[rid]:
            run_ts[rid] = ts
    if not run_ts:
        return []
    requested = str(run_id or "").strip()
    newest = requested if requested in run_ts else max(
        run_ts, key=lambda key: run_ts[key])

    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if (row.get("run_id") or "").strip() != newest:
            continue
        strategy = (row.get("strategy") or "unknown").strip() or "unknown"
        grouped.setdefault(strategy, []).append(row)

    ledger: list[dict[str, Any]] = []
    for strategy, trades in grouped.items():
        trades.sort(key=lambda row: _as_float(row.get("timestamp")))
        pnls = [_as_float(row.get("pnl_usd")) for row in trades]
        fees = sum(_as_float(row.get("fees_usd")) for row in trades)
        count = len(pnls)
        wins = sum(1 for pnl in pnls if pnl > 0)
        losing = sum(1 for pnl in pnls if pnl < 0)
        peak = 0.0
        cumulative = 0.0
        max_dd = 0.0
        for pnl in pnls:
            cumulative += pnl
            peak = max(peak, cumulative)
            max_dd = max(max_dd, peak - cumulative)
        ledger.append({
            "strategy": strategy,
            "trades": count,
            "net_pnl": round(sum(pnls), 6),
            "fees": round(fees, 6),
            "win_rate_pct": round(100.0 * wins / count, 2) if count else 0.0,
            "losing_trades": losing,
            "max_drawdown_usdt": round(max_dd, 6),
        })
    ledger.sort(key=lambda row: row["net_pnl"])
    return ledger


def fee_inclusive_metrics(summary: dict) -> dict[str, Any]:
    """Return fee-inclusive profitability metrics for a backtest summary.

    The summary exposes the *net* ``gross_pnl``, ``fees_paid`` and the
    broker-reported ``profit_factor``. The textbook PF (gross win / gross loss)
    cannot be rebuilt from those fields, so we expose a clearly-labelled proxy
    instead of quietly overwriting the reported PF:

        net_pnl = gross_pnl - fees_paid
        fee_inclusive_pf = net_pnl / max(fees_paid, EPSILON)

    This proxy is the fee-inclusive net edge earned per unit of fees paid.
    Values < 0 mean fees erase all gross profit; values > 1 mean the net edge
    exceeds fees. The original ``profit_factor`` is preserved separately.
    """
    try:
        gross = float(summary.get("gross_pnl", 0.0) or 0.0)
        fees = float(summary.get("fees_paid", 0.0) or 0.0)
    except (TypeError, ValueError):
        gross, fees = 0.0, 0.0
    net = gross - fees
    proxy = net / max(fees, EPSILON)
    reported = summary.get("profit_factor")
    return {
        "gross_pnl": gross,
        "fees_paid": fees,
        "net_pnl": net,
        "fee_inclusive_pf": proxy,
        "reported_profit_factor": reported,
        "definition": ("fee_inclusive_pf = (gross_pnl - fees_paid) / "
                       "max(fees_paid, epsilon); a net-PnL-to-fees coverage "
                       "proxy, NOT the classic gross-win/gross-loss PF"),
        "reported_is_fee_exclusive": True,
    }


def _load(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _summaries(limit: int = 5) -> list[tuple[Path, dict]]:
    rows = []
    for path in RESULTS.glob("offline_summary_*.json"):
        if path.stem.startswith("offline_summary_codex_"):
            continue
        data = _load(path)
        if isinstance(data, dict):
            rows.append((path, data))
    rows.sort(key=lambda item: item[0].stat().st_mtime, reverse=True)
    return rows[:limit]


def _eligible(summary: dict) -> tuple[bool, list[str]]:
    reasons = []
    if float(summary.get("closed_trades", 0) or 0) < 20:
        reasons.append("closed_trades < 20")
    if float(summary.get("return_pct", 0.0) or 0.0) <= 0:
        reasons.append("return_pct <= 0")
    if float(summary.get("win_rate_pct", 0.0) or 0.0) < 60.0:
        reasons.append("win_rate < 60%")
    if float(summary.get("profit_factor", 0.0) or 0.0) < 1.30:
        reasons.append("profit_factor < 1.30")
    if float(summary.get("max_drawdown_pct", 0.0) or 0.0) > 15.0:
        reasons.append("max_drawdown > 15%")
    return not reasons, reasons


class StrategyAgent(Agent):
    name = "StrategyAgent"

    def turn(self, context: dict[str, Any]) -> AgentResult:
        summaries = _summaries()
        if not summaries:
            self.log(context, "no offline summaries yet; study skipped")
            return AgentResult(self.name, True, "no backtest evidence yet",
                                detail={"summaries": 0})

        latest_path, latest = summaries[0]
        eligible, reasons = _eligible(latest)
        fee_metrics = fee_inclusive_metrics(latest)
        entries = latest.get("entries_by_strategy") or {}
        total_entries = sum(int(v or 0) for v in entries.values()) or 1
        ranked = sorted(
            entries.items(),
            key=lambda kv: int(kv[1] or 0), reverse=True)
        concentration = [(k, round(100.0 * int(v or 0) / total_entries, 1))
                         for k, v in ranked[:5]]

        priors = _load(POOL / "governor_priors.json") or {}
        cells = priors.get("cells") or {}
        positive_cells = [
            {"cell": key, "n": cell.get("n"), "wr": cell.get("wr"),
             "avg_r": cell.get("avg_r")}
            for key, cell in cells.items()
            if isinstance(cell, dict)
            and float(cell.get("n", 0) or 0) >= 5
            and float(cell.get("avg_r", 0.0) or 0.0) > 0
            and float(cell.get("wr", 0.0) or 0.0) >= 50.0
        ]
        positive_cells.sort(key=lambda row: float(row.get("avg_r", 0.0)), reverse=True)

        selection = (_load(POOL / "selection.json") or {}).get("enabled") or []
        # Match the study source run so ledger and backtest describe the same
        # experiment. Fall back to newest timestamp when it is absent.
        source_run = latest_path.stem.removeprefix("offline_summary_")
        ledger_strategies = strategy_ledger(run_id=source_run)
        advice: list[str] = []
        if not eligible:
            advice.append("Backtest is below the active-pool bar: " + ", ".join(reasons))
        if float(latest.get("profit_factor", 0.0) or 0.0) < 1.0:
            advice.append("PF < 1.0: disable the weakest strategy, not the pool")
        if fee_metrics["fees_paid"] > 0 and fee_metrics["fee_inclusive_pf"] < 0:
            advice.append(
                f"Fee-inclusive edge is negative (net PnL "
                f"{fee_metrics['net_pnl']:.2f} after {fee_metrics['fees_paid']:.2f} "
                f"fees): reported PF {fee_metrics['reported_profit_factor']} is "
                "fee-exclusive; cut fee drag before scaling.")
        if float(latest.get("win_rate_pct", 0.0) or 0.0) >= 60.0 and \
                float(latest.get("return_pct", 0.0) or 0.0) < 0:
            advice.append("High WR but negative return: fees/trade frequency are "
                          "eating edge; widen TP or raise entry selectivity")
        if concentration and concentration[0][1] > 45.0:
            advice.append(
                f"{concentration[0][0]} supplies {concentration[0][1]}% of entries; "
                "test it isolated before scaling risk")
        if positive_cells:
            advice.append("Prefer governor cells: " + ", ".join(
                f"{row['cell']} (WR {row['wr']:.1f}%, R {row['avg_r']:.2f})"
                for row in positive_cells[:3]))
        else:
            advice.append("No positive governor cell with n>=5; stay paper and gather evidence")

        study = {
            "generated_at": time.time(),
            "source": str(latest_path.relative_to(ROOT)),
            "eligible": eligible,
            "eligibility_blockers": reasons,
            "metrics": {
                **{k: latest.get(k) for k in (
                    "return_pct", "closed_trades", "win_rate_pct",
                    "profit_factor", "max_drawdown_pct", "annual_trade_freq")},
                "gross_pnl": fee_metrics["gross_pnl"],
                "fees_paid": fee_metrics["fees_paid"],
                "net_pnl": fee_metrics["net_pnl"],
                "fee_inclusive_pf": fee_metrics["fee_inclusive_pf"],
            },
            "fee_inclusive": {
                **fee_metrics,
                "net_pnl": fee_metrics["net_pnl"],
                "fee_inclusive_pf": fee_metrics["fee_inclusive_pf"],
            },
            "top_strategies": concentration,
            "ledger_strategies": ledger_strategies,
            "enabled": selection,
            "positive_governor_cells": positive_cells[:10],
            "advice": advice,
        }
        try:
            STUDY.write_text(json.dumps(study, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass
        self.log(context, ("eligible" if eligible else "not eligible") +
                 f"; {len(selection)} strategies; {len(positive_cells)} positive cells")
        context["strategy_study"] = study
        return AgentResult(self.name, True,
                            "study written to sim/results/strategy_study_latest.json",
                            detail=study)
