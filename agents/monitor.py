"""HTTP monitor for the resident Orchestrator.

Run:
    python3 -m agents.monitor --host 127.0.0.1 --port 8787

Routes:
    /            dark auto-refreshing HTML dashboard
    /api/status  JSON snapshot (log tail, planner, strategy study, alive)
"""
from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "logs" / "orchestrator.log"
PLANNER = ROOT / "sim" / "results" / "planner_plan_latest.json"
STUDY = ROOT / "sim" / "results" / "strategy_study_latest.json"
TMUX_SESSION = "v14orchestrator"


def _load(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _alive() -> bool:
    try:
        proc = subprocess.run(["tmux", "has-session", "-t", TMUX_SESSION],
                              capture_output=True, timeout=3)
        if proc.returncode == 0:
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc = subprocess.run(["pgrep", "-f", "python3 -u -m agents"],
                              capture_output=True, timeout=3)
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _log_lines(limit: int = 140) -> list[str]:
    try:
        return LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
    except OSError:
        return []


def status_payload() -> dict[str, Any]:
    lines = _log_lines()
    cycle = 0
    current = ""
    for line in lines:
        match = re.search(r"cycle (\d+) \(target", line)
        if match:
            cycle = int(match.group(1))
        if line.startswith("=== Orchestrator :: "):
            current = line.removeprefix("=== Orchestrator :: ").removesuffix(" ===")
    planner = _load(PLANNER) or {}
    study = _load(STUDY) or {}
    active_model = None
    llm_enabled = False
    for line in reversed(lines):
        match = re.search(r"LLM coding (ON|off) \(model=([^,\s]+)", line)
        if match:
            llm_enabled = match.group(1) == "ON"
            active_model = match.group(2)
            break
    if active_model is None:
        for line in reversed(lines):
            match = re.search(r"OpenRouterAgent coding session model=([^\s]+)", line)
            if match:
                llm_enabled = True
                active_model = match.group(1)
                break
    stats = {
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "alive": _alive(),
        "cycle": cycle,
        "current_step": current,
        "target_annual_return_pct": planner.get("target_annual_return_pct"),
        "annual_return_pct": (planner.get("annual") or {}).get("annual_return_pct"),
        "annual_pnl_usdt": (planner.get("annual") or {}).get("annual_pnl_usdt"),
        "satisfied": bool(planner.get("satisfied")),
        "llm_enabled": llm_enabled,
        "active_model": active_model,
        "plan": planner.get("plan") or [],
        "metrics": study.get("metrics") or planner.get("metrics") or {},
        "positive_cells": (study.get("positive_governor_cells") or [])[:5],
        "top_strategies": study.get("top_strategies") or [],
        "log_age_secs": round(time.time() - LOG.stat().st_mtime, 1)
        if LOG.is_file() else None,
        "log_lines": lines[-60:],
    }
    return stats


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>V14 Orchestrator Monitor</title>
<style>
:root{--bg:#0b1020;--card:#151b2e;--ink:#e7ecff;--muted:#8b96b5;--ok:#45d483;
--bad:#ff6b7a;--warn:#f5b84d;--line:#26304a}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace}
header{display:flex;gap:16px;align-items:center;justify-content:space-between;padding:18px 22px;border-bottom:1px solid var(--line)}
h1{font-size:17px;margin:0;letter-spacing:.4px}
.pill{padding:6px 10px;border-radius:999px;border:1px solid var(--line);background:#10162a;color:var(--muted)}
.pill.on{color:var(--ok);border-color:#2c6b52}.pill.off{color:var(--bad);border-color:#6b2f38}
.grid{display:grid;grid-template-columns:repeat(12,1fr);gap:14px;padding:18px 22px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;grid-column:span 4}
.card.wide{grid-column:span 12}
.card h2{font-size:13px;color:var(--muted);text-transform:uppercase;letter-spacing:.7px;margin:0 0 10px}
.kv{display:flex;gap:8px;justify-content:space-between;margin:4px 0}
.kv b{color:var(--ink)}
.num{font-size:30px;font-weight:700}
.ok{color:var(--ok)}.bad{color:var(--bad)}.warn{color:var(--warn)}
ul{margin:8px 0 0;padding:0;list-style:none}
li{padding:5px 0;border-top:1px solid #1f273d;color:var(--muted)}
pre{margin:0;white-space:pre-wrap;word-break:break-word;color:#c7d1ea;font-size:12px;max-height:520px;overflow:auto}
.bar{height:10px;border-radius:6px;background:#1d263d;overflow:hidden;margin-top:12px}
.bar i{display:block;height:100%;background:linear-gradient(90deg,#2b6df6,#45d483)}
td,th{padding:4px 8px;border-bottom:1px solid #1f273d;text-align:left}
footer{padding:14px 22px;color:var(--muted);border-top:1px solid var(--line)}
</style></head><body>
<header><h1>V14 · Orchestrator Monitor</h1>
<span id="alive" class="pill off">connecting…</span>
<span id="clock" class="pill">—</span></header>
<main class="grid">
 <section class="card"><h2>Annual return</h2>
  <div id="ret" class="num">—</div>
  <div class="kv"><span>target</span><b id="target">100%</b></div>
  <div class="bar"><i id="fill" style="width:0%"></i></div>
  <div class="kv"><span>PnL est.</span><b id="pnl">—</b></div>
 </section>
 <section class="card"><h2>Loop</h2>
  <div class="kv"><span>state</span><b id="state">—</b></div>
  <div class="kv"><span>cycle</span><b id="cycle">—</b></div>
  <div class="kv"><span>llm coding</span><b id="llm">—</b></div>
  <div class="kv"><span>active model</span><b id="model">—</b></div>
  <div class="kv"><span>step</span><b id="step">—</b></div>
  <div class="kv"><span>log age</span><b id="age">—</b></div>
 </section>
 <section class="card"><h2>Backtest metrics</h2>
  <div id="metrics"></div>
 </section>
 <section class="card wide"><h2>Planner next actions</h2><ul id="plan"></ul></section>
 <section class="card"><h2>Positive governor cells</h2><ul id="cells"></ul></section>
 <section class="card"><h2>Strategy concentration</h2><ul id="strat"></ul></section>
 <section class="card"><h2>Top metrics</h2><div id="metrics2"></div></section>
 <section class="card wide"><h2>Orchestrator log (last 60)</h2><pre id="log"></pre></section>
</main>
<footer>Read-only monitor · auto-refresh 5s · <span id="updated"></span></footer>
<script>
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function kv(obj){return Object.entries(obj||{}).map(([k,v])=>`<div class="kv"><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join('')}
async function tick(){
 try{
  const r=await fetch('/api/status',{cache:'no-store'}); const d=await r.json();
  document.getElementById('alive').textContent=d.alive?'orchestrator live':'orchestrator down';
  document.getElementById('alive').className='pill '+(d.alive?'on':'off');
  document.getElementById('clock').textContent=d.time;
  const ret=d.annual_return_pct, target=d.target_annual_return_pct||100;
  document.getElementById('ret').textContent=(ret==null?'—':ret.toFixed(2)+'%');
  document.getElementById('ret').className='num '+(ret!=null&&ret>=target?'ok':'bad');
  document.getElementById('target').textContent=target+'%';
  const pct=Math.max(0,Math.min(100,ret==null?0:(ret/target)*100));
  document.getElementById('fill').style.width=pct+'%';
  document.getElementById('pnl').textContent=(d.annual_pnl_usdt==null?'—':d.annual_pnl_usdt+' USDT');
  document.getElementById('state').textContent=d.satisfied?'TARGET MET':'RUNNING';
  document.getElementById('state').className=d.satisfied?'ok':'warn';
  document.getElementById('cycle').textContent=d.cycle||'—';
  document.getElementById('llm').textContent=d.llm_enabled?'ON':'off';
  document.getElementById('llm').className=d.llm_enabled?'ok':'';
  document.getElementById('model').textContent=d.active_model||'—';
  document.getElementById('step').textContent=d.current_step||'—';
  document.getElementById('age').textContent=(d.log_age_secs==null?'—':d.log_age_secs+'s');
  document.getElementById('metrics').innerHTML=kv(d.metrics);
  document.getElementById('metrics2').innerHTML=kv({daily_trades:d.metrics.annual_trade_freq,closed_trades:d.metrics.closed_trades});
  document.getElementById('plan').innerHTML=(d.plan||[]).map(x=>`<li>${esc(x)}</li>`).join('')||'<li>No plan yet</li>';
  document.getElementById('cells').innerHTML=(d.positive_cells||[]).map(c=>`<li>${esc(c.cell)} · WR ${esc(c.wr)}% · R ${esc(c.avg_r)}</li>`).join('')||'<li>none</li>';
  document.getElementById('strat').innerHTML=(d.top_strategies||[]).map(s=>`<li>${esc(s[0])} · ${esc(s[1])}%</li>`).join('')||'<li>none</li>';
  document.getElementById('log').textContent=(d.log_lines||[]).join('\\n');
  document.getElementById('updated').textContent='updated '+new Date().toLocaleTimeString();
 }catch(e){document.getElementById('alive').textContent='monitor error';document.getElementById('alive').className='pill off'}
}
tick(); setInterval(tick,5000);
</script></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "V14Monitor/1.0"

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - stdlib handler API
        path = self.path.split("?", 1)[0]
        if path == "/api/status":
            body = json.dumps(status_payload(), indent=2).encode("utf-8")
            self._send(200, body, "application/json")
        elif path in ("/", "/index.html"):
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        else:
            self._send(404, b"not found", "text/plain")

    def log_message(self, fmt: str, *args: Any) -> None:
        return  # keep the orchestrator log clean


def main() -> int:
    parser = argparse.ArgumentParser(description="V14 orchestrator HTML monitor")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[monitor] http://{args.host}:{args.port}/  (or /api/status)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
