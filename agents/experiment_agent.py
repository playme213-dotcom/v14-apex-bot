"""ExperimentAgent: controlled offline experiments for candidate strategies.

Opt-in only. When ``context['experiments_enabled']`` is true, the agent replays
each candidate strategy from ``live/strategy_pool/selection.json`` through
``slot_engine_offline_testing.py`` (one strategy per run, per the testing law),
parses the resulting ``sim/results/offline_summary_*.json``, and scores a
fee-inclusive profit factor from ``gross_pnl``/``profit_factor``/``fees_paid``.
It never trades; it writes an advisory report to
``sim/results/experiment_latest.json``.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from .base import Agent, AgentResult

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "sim" / "results"
POOL = ROOT / "live" / "strategy_pool"
SCRIPT = ROOT / "slot_engine_offline_testing.py"
REPORT = RESULTS / "experiment_latest.json"

DEFAULT_TIMEOUT = 900.0
OFFLINE_ENV = {
    "MARKET_DATA_STALE_SECS": "999999999999",
    "VOLUME_LEVEL1_MIN_RVOL": "0",
    "VOLUME_LEVEL2_MIN_RVOL": "0",
    "VOLUME_LEVEL3_MIN_RVOL": "0",
    "VOLUME_LEVEL4_MIN_RVOL": "0",
    "VOLUME_LEVEL5_MIN_RVOL": "0",
    "ENTRY_GATE_ENABLED": "false",
}


def _load(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def candidate_keys() -> list[str]:
    """Strategy keys enabled in the live selection, de-duplicated."""
    selection = _load(POOL / "selection.json") or {}
    seen: list[str] = []
    for key in selection.get("enabled") or []:
        name = str(key).strip().upper()
        if name and name not in seen:
            seen.append(name)
    return seen


def score_summary(summary: dict) -> dict[str, float]:
    """Fee-inclusive metrics.

    ``profit_factor`` and ``gross_pnl`` are fee-exclusive. Recover gross profit
    and gross loss from them, subtract ``fees_paid``, and report the resulting
    net profit factor alongside net PnL.
    """
    gross_pnl = float(summary.get("gross_pnl", 0.0) or 0.0)
    fees = float(summary.get("fees_paid", 0.0) or 0.0)
    net_pnl = round(gross_pnl - fees, 4)
    raw_pf = summary.get("profit_factor")
    try:
        pf = float(raw_pf)
    except (TypeError, ValueError):
        pf = None
    gross_pf = round(pf, 3) if pf is not None else None
    net_pf = 0.0
    if pf is not None and pf > 1.0:
        gross_loss = gross_pnl / (pf - 1.0)
        if gross_loss > 0:
            # Fee-inclusive PF = (gross profit - fees) / gross loss
            #                   = pf - fees / gross_loss.
            net_pf = round(max(0.0, pf - fees / gross_loss), 3)
    return {
        "gross_pnl": round(gross_pnl, 4),
        "fees_paid": round(fees, 4),
        "net_pnl": net_pnl,
        "profit_factor": gross_pf,
        "fee_inclusive_profit_factor": net_pf,
    }


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _eligible(metrics: dict, summary: dict) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if float(summary.get("closed_trades", 0) or 0) < 20:
        reasons.append("closed_trades < 20")
    if float(metrics["net_pnl"]) <= 0:
        reasons.append("net_pnl <= 0")
    if float(summary.get("win_rate_pct", 0.0) or 0.0) < 60.0:
        reasons.append("win_rate < 60%")
    if float(metrics["fee_inclusive_profit_factor"]) < 1.30:
        reasons.append("fee-inclusive PF < 1.30")
    if float(summary.get("max_drawdown_pct", 0.0) or 0.0) > 15.0:
        reasons.append("max_drawdown > 15%")
    return not reasons, reasons


def build_recommendations(rows: list[dict]) -> list[str]:
    advice: list[str] = []
    scored = [row for row in rows if row.get("ok")]
    if not scored:
        advice.append("No experiment completed; keep the current selection.")
        return advice
    scored.sort(key=lambda row: (row["metrics"]["fee_inclusive_profit_factor"],
                                 row["metrics"]["net_pnl"]), reverse=True)
    best = scored[0]
    advice.append(
        f"Best fee-inclusive PF: {best['strategy']} "
        f"(PF {best['metrics']['fee_inclusive_profit_factor']:.2f}, "
        f"net {best['metrics']['net_pnl']:+.2f} USDT).")
    keep = [row["strategy"] for row in scored if row["eligible"]]
    drop = [row["strategy"] for row in scored if not row["eligible"]]
    if keep:
        advice.append("Keep: " + ", ".join(keep) + ".")
    if drop:
        advice.append("Drop/retest: " + ", ".join(drop) + ".")
    fee_drag = [row["strategy"] for row in scored
                if row["metrics"]["gross_pnl"] > 0
                and row["metrics"]["net_pnl"] <= 0]
    if fee_drag:
        advice.append("Fee drag turns gross-positive into net-negative: "
                      + ", ".join(fee_drag) + ".")
    advice.append("Experiments are in-sample; confirm each key with a "
                  "walk-forward full-year isolated run before promotion.")
    return advice


class ExperimentAgent(Agent):
    name = "ExperimentAgent"

    def __init__(self, timeout: float = DEFAULT_TIMEOUT) -> None:
        self.default_timeout = float(timeout)

    def _run_backtest(self, key: str, timeout: float) -> tuple[Path | None, str]:
        run_id = f"experiment_{key.lower()}_{int(time.time() * 1000)}"
        summary_path = RESULTS / f"offline_summary_{run_id}.json"
        cmd = [
            "python3", "-u", str(SCRIPT),
            "--strategy", key,
            "--start-index", "0",
            "--max-bars", "0",
            "--run-id", run_id,
            "--quiet",
        ]
        env = dict(os.environ)
        env.update(OFFLINE_ENV)
        try:
            proc = subprocess.run(
                cmd, cwd=str(ROOT), env=env, timeout=timeout,
                capture_output=True, text=True)
        except subprocess.TimeoutExpired:
            return None, f"{key}: timed out after {timeout:.0f}s"
        except OSError as exc:
            return None, f"{key}: subprocess error: {exc}"
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:]
            return None, f"{key}: exit {proc.returncode} {tail[-1] if tail else ''}"
        if not summary_path.is_file():
            return None, f"{key}: summary not written ({summary_path.name})"
        return summary_path, ""

    def turn(self, context: dict[str, Any]) -> AgentResult:
        if not context.get("experiments_enabled"):
            self.log(context, "experiments disabled (opt-in); skipping")
            return AgentResult(self.name, True, "experiments disabled",
                                detail={"enabled": False})

        keys = [str(k).strip().upper()
                for k in (context.get("experiment_strategies")
                          or candidate_keys()) if str(k).strip()]
        keys = list(dict.fromkeys(keys))
        if not keys:
            self.log(context, "no candidate strategies in selection.json")
            record = {"generated_at": time.time(), "enabled": True,
                      "candidates": [], "rows": [],
                      "recommendations": ["No candidate strategies configured."]}
            self._write(record)
            context["experiment"] = record
            return AgentResult(self.name, True, "no candidates", detail=record)

        timeout = float(context.get("experiment_timeout", self.default_timeout))
        rows: list[dict] = []
        for key in keys:
            self.log(context, f"backtest {key} (timeout {timeout:.0f}s)")
            path, error = self._run_backtest(key, timeout)
            if path is None:
                rows.append({"strategy": key, "ok": False, "error": error,
                             "metrics": {}, "eligible": False,
                             "eligibility_blockers": [error]})
                continue
            summary = _load(path) or {}
            metrics = score_summary(summary)
            eligible, blockers = _eligible(metrics, summary)
            rows.append({
                "strategy": key,
                "ok": True,
                "summary_file": _rel(path),
                "metrics": metrics,
                "closed_trades": summary.get("closed_trades"),
                "win_rate_pct": summary.get("win_rate_pct"),
                "return_pct": summary.get("return_pct"),
                "max_drawdown_pct": summary.get("max_drawdown_pct"),
                "eligible": eligible,
                "eligibility_blockers": blockers,
            })

        recommendations = build_recommendations(rows)
        record = {
            "generated_at": time.time(),
            "enabled": True,
            "timeout_secs": timeout,
            "candidates": keys,
            "rows": rows,
            "recommendations": recommendations,
        }
        self._write(record)
        context["experiment"] = record
        ran = sum(1 for row in rows if row.get("ok"))
        msg = (f"{ran}/{len(keys)} experiments complete; "
               f"{sum(1 for row in rows if row.get('eligible'))} eligible")
        self.log(context, msg)
        return AgentResult(self.name, ran > 0, msg, detail=record,
                            changes=[])

    def _write(self, record: dict) -> None:
        try:
            REPORT.write_text(json.dumps(record, indent=2) + "\n",
                              encoding="utf-8")
        except OSError:
            pass
