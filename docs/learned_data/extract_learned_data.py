#!/usr/bin/env python3
"""Extract the learned outcomes from the V14 P3/Governor emulator runtime log.

Source (read-only):
  /home/local-ai/v21/v14 strategy/LOCAL_GATE_RUNTIME_OUTPUT/full_runtime_logs.jsonl

Outputs (this folder):
  governor_decisions.jsonl   one row per Governor FINAL ACTION (context + level audit)
  trade_outcomes.jsonl       one row per P2 live trade outcome review (WIN/LOSS + reward_r)
  h1_impulse_origin.jsonl    one row per P1 H1 impulse-origin assessment
  telemetry_events.jsonl     P4 supervisor + team trade-monitor events
  indicator_snapshot.jsonl   flat indicator values at each Governor decision
  governor_aggregate.json    per-pattern win rate / leverage learned from real outcomes
"""
import json, re, os, collections

SRC = "/home/local-ai/v21/v14 strategy/LOCAL_GATE_RUNTIME_OUTPUT/full_runtime_logs.jsonl"
OUT = os.path.dirname(os.path.abspath(__file__))
HEAD_RE = re.compile(r"([A-Z][A-Z0-9_]{1,30})=([^|]+)")


def parse_head(msg):
    """Parse KEY=value tokens that appear before the DETAIL=|...| audit pipe."""
    head = msg.split("DETAIL=", 1)[0]
    return {k: v.strip() for k, v in HEAD_RE.findall(head)}


def parse_detail(msg):
    d = {}
    if "DETAIL=" in msg:
        det = msg.split("DETAIL=", 1)[1]
        for k, v in HEAD_RE.findall(det):
            if k not in d:
                d[k] = v.strip()
    return d


def parse_level_audit(msg):
    """Return [{level, source, n, wr, tol, pass, tier}] from the L#:..:.. audit trail."""
    rows = []
    if "DETAIL=" not in msg:
        return rows
    for seg in msg.split("DETAIL=", 1)[1].split("|"):
        parts = dict(p.split(":", 1) for p in seg.split(":") if ":" in p)
        if "L1" in seg and "N=" in seg:
            lvl = int(re.search(r"L(\d)", seg).group(1))
            def num(key):
                m = re.search(key + r"=([\-0-9.]+)", seg)
                return float(m.group(1)) if m else None
            rows.append({"level": lvl, "source": parts.get("L{}".format(lvl)),
                         "n": num("N"), "wr": num("WR"), "tol": num("TOL"),
                         "pass": num("PASS"), "tier": num("TIER")})
    return rows


gov, outc, imp, telem, ind = [], [], [], [], []
with open(SRC, errors="ignore") as f:
    for line in f:
        line = line.strip().rstrip("\\n")
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        m = d.get("message", "")
        bar, ts = d.get("bar"), d.get("timestamp")
        if "[GOVERNOR FINAL ACTION]" in m:
            head, det = parse_head(m), parse_detail(m)
            row = {"bar": bar, "timestamp": ts, **head, **det, "levels": parse_level_audit(m)}
            gov.append(row)
            ind.append({k: row.get(k) for k in (
                "bar", "timestamp", "ACTION", "SIDE", "SIGNAL_PATTERN", "DATASET",
                "STRUCTURE_TYPE", "ADX", "ATR_RATIO", "SIZE_FRACTION",
                "GOVERNOR_SELECTED_LEVEL", "FINAL_LEVERAGE", "PASS_SUM",
                "PASS_AVG_WR", "PASS_AVG_TOL")})
        elif "[P2 LIVE TRADE OUTCOME REVIEW]" in m:
            outc.append({"bar": bar, "timestamp": ts, **parse_head(m)})
        elif "[H1 IMPULSE ORIGIN]" in m:
            imp.append({"bar": bar, "timestamp": ts, **parse_head(m)})
        elif "[P4 LIVE SUPERVISOR]" in m or "[TEAM TRADE MONITOR]" in m:
            telem.append({"bar": bar, "timestamp": ts, "message": m})


def dump(name, rows):
    with open(os.path.join(OUT, name), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


dump("governor_decisions.jsonl", gov)
dump("trade_outcomes.jsonl", outc)
dump("h1_impulse_origin.jsonl", imp)
dump("telemetry_events.jsonl", telem)
dump("indicator_snapshot.jsonl", ind)

# Join Governor decisions to the follow-on trade outcome by side+pattern window.
agg = collections.defaultdict(lambda: {"entries": 0, "wins": 0, "losses": 0,
                                       "r_sum": 0.0, "r_n": 0, "lev_sum": 0.0})
by_pattern_outcome = collections.Counter()
for o in outc:
    pat = o.get("UNIVERSAL_MATCH_PATTERN") or o.get("SIGNAL_PATTERN") or "UNKNOWN"
    res = (o.get("outcome") or "?").upper()
    by_pattern_outcome[(pat, res)] += 1

for r in gov:
    pat = r.get("UNIVERSAL_MATCH_PATTERN") or r.get("SIGNAL_PATTERN") or "UNKNOWN"
    a = agg[pat]
    a["entries"] += 1
    try:
        a["lev_sum"] += float(str(r.get("FINAL_LEVERAGE", "")).replace("X", ""))
    except ValueError:
        pass

summary = []
for pat, a in sorted(agg.items(), key=lambda kv: -kv[1]["entries"]):
    wins = by_pattern_outcome[(pat, "WIN")]
    losses = by_pattern_outcome[(pat, "LOSS")]
    st = {
        "pattern": pat,
        "governor_entries": a["entries"],
        "avg_leverage": round(a["lev_sum"] / a["entries"], 2) if a["entries"] else None,
        "outcomes_win": wins,
        "outcomes_loss": losses,
        "win_rate_pct": round(100.0 * wins / (wins + losses), 1) if (wins + losses) else None,
    }
    summary.append(st)

with open(os.path.join(OUT, "governor_aggregate.json"), "w") as fh:
    json.dump({"source": SRC,
               "rows": {"governor_decisions": len(gov), "trade_outcomes": len(outc),
                        "h1_impulse_origin": len(imp), "telemetry_events": len(telem)},
               "patterns": summary}, fh, indent=1)

print("wrote", OUT)
print("rows:", len(gov), "gov,", len(outc), "outcomes,", len(imp), "impulse,", len(telem), "telem")
for s in summary:
    print(f"  {s['pattern']:45s} gov_n={s['governor_entries']:3d} "
          f"lev={s['avg_leverage']} W/L={s['outcomes_win']}/{s['outcomes_loss']} "
          f"WR={s['win_rate_pct']}")
