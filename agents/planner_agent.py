"""PlannerAgent: decide whether the bot is profitable enough to stop.

The Orchestrator no longer stops just because the test suite is green. This
agent converts the latest backtest into an annualised PnL estimate, compares it
to the operator target (default: 100 USDT/year), and writes the next action plan
to ``sim/results/planner_plan_latest.json``.
"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .base import Agent, AgentResult
from .strategy_agent import fee_inclusive_metrics

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "sim" / "results"
PLAN = RESULTS / "planner_plan_latest.json"


def _load(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _latest_summary() -> tuple[Path | None, dict]:
    rows = []
    for path in RESULTS.glob("offline_summary_*.json"):
        if path.stem.startswith("offline_summary_codex_"):
            continue
        data = _load(path)
        if isinstance(data, dict):
            rows.append((path, data))
    rows.sort(key=lambda item: item[0].stat().st_mtime, reverse=True)
    return rows[0] if rows else (None, {})


def _rel(path: Path | None) -> str:
    if not path:
        return ""
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _span_days(summary: dict) -> float:
    try:
        start = datetime.fromisoformat(str(summary.get("start")))
        end = datetime.fromisoformat(str(summary.get("end")))
        days = (end - start).total_seconds() / 86400.0
        return max(days, 1.0)
    except (TypeError, ValueError):
        return 365.0


def annualise(summary: dict) -> dict[str, float]:
    """Compound the backtest window to a one-year PnL estimate."""
    start_eq = float(summary.get("start_equity", 0.0) or 0.0)
    end_eq = float(summary.get("end_equity", 0.0) or 0.0)
    days = _span_days(summary)
    if start_eq <= 0:
        return {"days": days, "annual_return_pct": 0.0,
                "annual_pnl_usdt": 0.0, "window_return_pct": 0.0}
    growth = end_eq / start_eq if start_eq else 1.0
    if growth > 0:
        annual_growth = growth ** (365.0 / days)
    else:
        annual_growth = 0.0
    annual_pnl = start_eq * (annual_growth - 1.0)
    return {
        "days": round(days, 2),
        "window_return_pct": round(100.0 * (growth - 1.0), 3),
        "annual_return_pct": round(100.0 * (annual_growth - 1.0), 3),
        "annual_pnl_usdt": round(annual_pnl, 2),
    }


def build_plan(study: dict, metrics: dict, target: float) -> list[str]:
    plan: list[str] = []
    pf = float(metrics.get("profit_factor", 0.0) or 0.0)
    fee_pf = metrics.get("fee_inclusive_pf")
    fees = float(metrics.get("fees_paid", 0.0) or 0.0)
    wr = float(metrics.get("win_rate_pct", 0.0) or 0.0)
    dd = float(metrics.get("max_drawdown_pct", 0.0) or 0.0)
    ret = float(metrics.get("return_pct", 0.0) or 0.0)
    if ret <= 0:
        plan.append("Cut the negative carry: disable the lowest-PF strategy first, "
                    "then re-run the full-year isolated backtest.")
    if pf < 1.30:
        plan.append("Raise entry selectivity (score/funnel) until PF >= 1.30 "
                    "before increasing risk.")
    if fees > 0 and fee_pf is not None:
        if float(fee_pf) < 0:
            plan.append(
                f"Fee-inclusive PF is {float(fee_pf):.3f} (<0): fees erase gross "
                f"Pnl (net {metrics.get('net_pnl', 0.0):.2f} after {fees:.2f} "
                "fees). The reported PF is fee-exclusive; cut churn before "
                "increasing risk.")
        elif float(fee_pf) < 1.0:
            plan.append(
                f"Fee-inclusive PF is {float(fee_pf):.3f} (<1.0): net edge is "
                "thin relative to fees; phase out the highest-turnover strategy.")
    if wr >= 60.0 and ret < 0:
        plan.append("High WR + negative return: reduce trade frequency and widen "
                    "TP to stop fees eating the edge.")
    if dd > 10.0:
        plan.append("Trim per-trade risk; drawdown is above the 10% comfort band.")
    cells = study.get("positive_governor_cells") or []
    if cells:
        plan.append("Promote the best governor cell(s): " + ", ".join(
            f"{row['cell']} (R {row['avg_r']:.2f})" for row in cells[:3]))
    plan.append(f"Target is {target:.0f}% annual PnL; keep paper/DRY_RUN until "
                "the annualised estimate clears it.")
    return plan


class PlannerAgent(Agent):
    name = "PlannerAgent"

    def turn(self, context: dict[str, Any]) -> AgentResult:
        target_pct = float(context.get("target_annual_return_pct", 100.0))
        target = target_pct  # plan text uses percent now
        study = context.get("strategy_study") or {}
        source, summary = _latest_summary()
        if not summary:
            plan = ["No offline summary yet: collect a one-year backtest before "
                    f"judging the {target:.0f} USDT/year target."]
            self.log(context, "no backtest evidence; continuing loop")
            context["planner"] = {"target_annual_return_pct": target_pct,
                                   "satisfied": False, "plan": plan}
            return AgentResult(self.name, False, "no backtest evidence",
                                detail={"target_annual_return_pct": target_pct,
                                        "plan": plan})

        annual = annualise(summary)
        fee_metrics = fee_inclusive_metrics(summary)
        metrics = study.get("metrics") or {
            "return_pct": summary.get("return_pct"),
            "profit_factor": summary.get("profit_factor"),
            "win_rate_pct": summary.get("win_rate_pct"),
            "max_drawdown_pct": summary.get("max_drawdown_pct"),
        }
        metrics = {**metrics,
                   "gross_pnl": fee_metrics["gross_pnl"],
                   "fees_paid": fee_metrics["fees_paid"],
                   "net_pnl": fee_metrics["net_pnl"],
                   "fee_inclusive_pf": fee_metrics["fee_inclusive_pf"]}
        fee_blocked = (fee_metrics["fees_paid"] > 0
                       and fee_metrics["fee_inclusive_pf"] < 0)
        satisfied = (annual["annual_return_pct"] >= target_pct
                     and not fee_blocked)
        plan = build_plan(study, metrics, target_pct)
        record = {
            "generated_at": time.time(),
            "target_annual_return_pct": target_pct,
            "satisfied": satisfied,
            "source": _rel(source),
            "annual": annual,
            "metrics": metrics,
            "fee_inclusive": fee_metrics,
            "fee_inclusive_blocked": fee_blocked,
            "plan": plan,
        }
        try:
            PLAN.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass
        context["planner"] = record
        fee_note = (f"; fee-inclusive PF {fee_metrics['fee_inclusive_pf']:.3f}"
                    if fee_metrics["fees_paid"] > 0 else "; no fees reported")
        msg = (f"annual return {annual['annual_return_pct']:.2f}% / target "
               f"{target_pct:.2f}% — {'MET' if satisfied else 'not met, continue'}"
               + fee_note)
        self.log(context, msg)
        return AgentResult(self.name, satisfied, msg, detail=record)
