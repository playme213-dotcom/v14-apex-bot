# AGENTS.md — V14 Apex Bot (Company-Level Trading Bot)

Scope: the entire repository (`v14-apex-bot`). This is the single source of truth
for engineers and agents working on this bot. Strategy/engine ownership doctrine
for `for_improvement/` lives in `for_improvement/AGENTS.md`; read both and obey
the stricter of the two where they overlap.

## Version
- Local: `v14.10.162` (see `VERSION` file)
- Remote Vultr: `v14.10.144` at `root@45.76.202.148:/root/v14-bot`, tmux sessions
  `v14engine` (headless engine) and `v14bot` (Textual Board)
- `DRY_RUN=true` (paper trade). NOT yet live for real money.

## Repo / Remote access
- GitHub: https://github.com/playme213-dotcom/v14-apex-bot.git
- PAT: `$HOME/.v14_github_token` (configured; push access verified against `main`)
- Branch: `main` — local is ahead of origin; **commit now, push only when told.**

## SSH / Vultr guide (connect.sh)
Run `./connect.sh` from the repo root. Menu options:
- `[1]` SSH shell -> `ssh -i ~/.ssh/id_ed25519 root@45.76.202.148`
- `[2]` Deploy changed files to Vultr (`deploy_local_files`) + validate + show version
- `[5]` Safe post-trade deploy (interlocks if positions are open)
- `[6]` Attach Textual Board -> `tmux attach -t v14bot`
- `[16]` Clean live deploy (wipe `/root/v14-bot`, sync local `live/`, restart)
- `[10]` Show this PC's SSH public key / authorize on server
- `[11]` Install this PC's key via root password (one-time bootstrap)

Direct SSH one-liner: `ssh -i ~/.ssh/id_ed25519 root@45.76.202.148`

Authorize this PC's public key on the server (run from a PC that already has access):
```
ssh -i /path/to/working/key root@45.76.202.148 \
  "mkdir -p ~/.ssh && chmod 700 ~/.ssh \
   && echo '<PUBLIC_KEY>' >> ~/.ssh/authorized_keys \
   && chmod 600 ~/.ssh/authorized_keys"
```
Then test with `./connect.sh` -> option `[1]`. See `connect.sh` option `[10]`/`[11]`
for the public key text and bootstrap steps.

## __pycache__ clearing rule (non-negotiable)
After every edit and after every deploy, clear `__pycache__`:
```
# Locally (repo root):
find . -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null
find . -name "*.pyc" -delete 2>/dev/null

# On Vultr:
ssh -i ~/.ssh/id_ed25519 root@45.76.202.148 \
  "find /root/v14-bot -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null; \
   find /root/v14-bot -name '*.pyc' -delete 2>/dev/null"
```
Then run `py_compile` on every edited `.py` before deploy:
`python -m py_compile <file>` (or `./venv/bin/python -m py_compile` on Vultr).

## Deploy workflow (company level)
1. Edit code locally.
2. `py_compile` every edited file; clear `__pycache__`.
3. Commit locally (do not push unless told).
4. Push to `origin/main` when instructed.
5. Deploy to Vultr: `./connect.sh` -> `[2]` (or `[5]` safe post-trade, `[16]` clean).
6. Restart engine: kill tmux `v14engine`/`v14bot`, start `live/start.py` in `v14engine`
   and `v14_board.py` in `v14bot`.
7. Confirm `DRY_RUN=true`, no errors, ~60s scan cycles. Append release notes to
   `live/version.md` and bump `VERSION`.

## Agent orchestration (main orchestrator + job subagents)
The Codex session is the **main orchestrator**. It owns the loop:
`python3 -m agents` → TestAgent → Telegram/MainMarket/SubMarket/Copy/Client
→ Implement/Optimize → Strategy → Planner. The resident process is unbounded;
it stops only when PlannerAgent reports annual return >= the operator target or
the operator kills the session. Mechanical failures are repaired by FixAgent;
code changes are delegated to built-in Codex **subagents**.

How to run the loop:
```
PYTHONPATH="$PWD/.venv-tui/lib/python3.12/site-packages" \
  python3 -m agents --target-annual-return 100 --cycle-sleep 120
# optional controlled offline replays (one strategy per run, ~7-8 min each):
PYTHONPATH="$PWD/.venv-tui/lib/python3.12/site-packages" \
  python3 -m agents --target-annual-return 100 --experiments
```
Monitor: `python3 -m agents.monitor --host 0.0.0.0 --port 8787` (read-only HTML
at `/`, JSON at `/api/status`). Resident tmux sessions: `v14orchestrator`,
`v14monitor`.

Job-named Python agents (deterministic, no LLM calls):
`TestAgent`, `FixAgent`, `TelegramAgent`, `MainMarketAgent`, `SubMarketAgent`,
`CopyAgent`, `ClientAgent`, `ImplementAgent`, `OptimizeAgent`,
`StrategyAgent`, `ExperimentAgent`, `PlannerAgent`, `DeployAgent`.

`OpenRouterAgent` is the opt-in LLM coder. It calls OpenRouter through
`BASE_URL`/`OPENAI_API_KEY` (default model `@preset/free-to-paid`; override with
`V14_CODE_MODEL` or `--llm-model`). Tools: `list_files`, `read_file`,
`search_text`, `replace_in_file`, `write_file`, `compile_files`, `run_tests`,
`git_diff_stat`, `git_diff`, `git_status`. With the vendored backend (`agents/agent_tools.py`, plus
`agents/advanced_tools.py`) it also
gets atomic `patch_workspace_file` / `edit_workspace_lines`, `grep_workspace`,
`find_workspace_files`, `check_python_file`, `run_project_checks`, `run_pytest`,
`inspect_project`, and guarded `execute_terminal`. Repo paths only; `.env`, keys,
`.git`, venvs and `__pycache__` are denied, and risky shell commands return
`confirmation_required` without running. Touched files are backed up and
rolled back when compile/focused tests fail. Enable explicitly:
```
python3 -m agents --llm-code --llm-model @preset/free-to-paid --llm-every 3
# fixed job instead of the auto planner job:
python3 -m agents --llm-code --llm-task "Fix X in agents/foo.py"
```
Without `--llm-code` the agent returns "LLM coding disabled" and costs nothing.
Every agent receives the same repo-scoped tools through
`context["toolbox"].call(name, args)`; the coding job runs on cycle 1 and then
every `--llm-every N` cycles, but only when a concrete task exists (operator
task, failing tests, or a planner action). Jobs are action-first: max two
inspection steps, then one minimal edit + verification.

Codex subagents (built-in `spawn_agent`) are the coders. The main orchestrator
must:
1. Write a concrete, bounded job with a **disjoint write set** per subagent.
2. Tell it to edit files directly, run `py_compile` + focused tests, and list
   changed files.
3. Review the patch as the main orchestrator; never let two subagents edit the
   same file.
4. Run the full suite, refresh `FILES`/`MANIFEST.sha256`, clear `__pycache__`,
   commit (push only when told), then restart `v14orchestrator`.
5. Keep every change paper/DRY_RUN until a full-year walk-forward clears the
   eligibility law. Subagents never place live orders.

### Project subagents (`.codex/agents/*.toml`)

The main Codex session is the orchestrator. Project-scoped subagents are:

| Agent | Mirrors | Sandbox | Job |
|---|---|---|---|
| `test_agent` | TestAgent | workspace-write | py_compile + focused/full pytest |
| `fix_agent` | FixAgent | workspace-write | mechanical compile/test repairs |
| `telegram_agent` | TelegramAgent | workspace-write | client/admin TG UX, buttons, deposit |
| `main_market_agent` | MainMarketAgent | read-only | trained main book, selector, priority |
| `sub_market_agent` | SubMarketAgent | read-only | SUB 11-15, swing 16-20, phase/switch |
| `copy_agent` | CopyAgent | read-only | copier mirror, side, rental, exits |
| `client_agent` | ClientAgent | workspace-write | human copier flow through TG |
| `implement_agent` | ImplementAgent | workspace-write | bounded feature spec |
| `optimize_agent` | OptimizeAgent | workspace-write | churn, fees, DD, risk tuning |
| `strategy_agent` | StrategyAgent | read-only | SR profitability and eligibility |
| `experiment_agent` | ExperimentAgent | workspace-write | full-year offline replays |
| `planner_agent` | PlannerAgent | read-only | annualise PnL, target verdict, plan |
| `deploy_agent` | DeployAgent | workspace-write | explicit deploy, sync, restart |
| `openrouter_agent` | OpenRouterAgent | workspace-write | tool-using coder, bounded edits |
| `orchestrator` | Orchestrator | read-only | planning; main session owns spawning |
| `monitor` | monitor.py | read-only | cycle, logs, model, alive status |
| `reviewer` | extra | read-only | diff/security/regression audit |

Spawn explicitly with a bounded job and a **disjoint write set**, e.g.:
```
Spawn `test_agent` to run the full suite after these edits. In parallel, spawn
`reviewer` to audit only live/strategy_pool/selection.json (read-only).
```
Never spawn two writers on the same file. The orchestrator reviews every patch,
runs the final suite, refreshes `FILES`/`MANIFEST.sha256`, clears
`__pycache__`, and commits. `max_threads=4`, `max_depth=1` in
`.codex/config.toml`; subagents may not recursively spawn their own children.

### Codex subagents guide (TOML)

Codex supports custom subagents through TOML files. Scope them globally in
`~/.codex/agents/<name>.toml` or project-locally in
`.codex/agents/<name>.toml`. A file named after a built-in role (`default`,
`worker`, `explorer`) overrides that role. This repo uses project-local files
so the roster travels with the bot.

Per-agent fields:
```toml
name = "reviewer"
description = "Reviews diffs for bugs, security risks, and regressions."
model = "gpt-5.3-codex-spark"          # optional; omit to inherit the parent
model_reasoning_effort = "high"         # optional: low, medium, high
sandbox_mode = "read-only"              # read-only or workspace-write
nickname_candidates = ["Atlas", "Echo"]

developer_instructions = """
Review the requested diff carefully. Do not modify files. Return prioritized
findings with file/line evidence and a concise verdict.
"""
```
An agent TOML may also carry an `[mcp_servers]` block when only that role needs
extra tools.

Global limits live in `.codex/config.toml` (or `~/.codex/config.toml`):
```toml
[agents]
enabled = true
max_threads = 4
max_depth = 1
```

Triggering and inspection:
- Custom agents are not auto-invoked merely because files exist. Name them
  explicitly: "Spawn `strategy_agent` to rank the SR ledger, and spawn
  `reviewer` read-only on the resulting diff."
- Use `/subagents` (or `/agent`) in the CLI to inspect threads, steer a thread,
  or answer approvals.
- `spawn_agents_on_csv` can fan out repetitive jobs across multiple agents.
- `max_depth=1` prevents child agents from spawning their own children, so the
  main Codex session remains the only orchestrator.

## Sub-market scalper (slots 11-15)
- 5 sub-market slots, separate budget.
- Funnel: entry needs `3/4` with mandatory core `candle,volume,trend`; sweep is
  optional and only completes `4/4` (cannot rescue a missing core flag).
- Freshness: prior closed bar must be below the chosen threshold.
- Volume gate: min ~$10M USDT 24h quote volume (`SUB_VOLUME_LOW` vs
  `SUB_VOLUME_MISSING`).
- Phase change confirm: new label in `2/3` of last 3 closed 1h bars, or `4/6` of
  last 6; otherwise hold previous phase.
- LONG leverage capped (default `2x`); SHORT keeps normal governor cap.
- Auto-pick picks de-correlated markets vs main market bias (metals / company /
  alts). SHORT only on confirmed bearish phase; LONG on bullish.

## Swing sleeve pool (slots 16-20, v14.10.144)
- 5 swing slots, separate budget (30% of free margin default, 10% per-slot cap).
- Entries: HTF close-of-candle (1h default), SR strategy trigger — not 1m timing.
- Stops: ATR-multiplied (`2x` SL / `4x` TP default), LONG leverage capped at `2x`.
- Exits: max hold 48h default, SL/TP hits, HTF trend fade after 3 scans.
- Auto-pick shares candidate pools with sub-market, de-correlated vs main market.

## Testing law
- Test **one strategy per run**; full year (`--start-index 0 --max-bars 0`).
- Eligibility for active pool: ≥20 closed trades, positive return, WR ≥ 60%,
  PF ≥ 1.30, max DD ≤ 15% (one-year isolated run).
- Offline test env knobs:
  `MARKET_DATA_STALE_SECS=999999999999 VOLUME_LEVEL*_MIN_RVOL=0 ENTRY_GATE_ENABLED=false`

## Local testing (no Vultr needed)

Run the engine locally in paper mode with visible console output:
```
V14_CONSOLE_LOG=1 LOG_DIR=logs python3 -u slot_engine.py
```
- `V14_CONSOLE_LOG=1` surfaces engine + dashboard messages on stdout
- `LOG_DIR=logs` writes `sub_debug.log` locally (honours `LOG_DIR` env)
- Ctrl+C stops; engine connects to Gate.io feed and runs shadow paper trades

Offline single-strategy backtest (full year, SOL 1m CSV):
```
MARKET_DATA_STALE_SECS=999999999999 VOLUME_LEVEL1_MIN_RVOL=0 VOLUME_LEVEL2_MIN_RVOL=0 VOLUME_LEVEL3_MIN_RVOL=0 VOLUME_LEVEL4_MIN_RVOL=0 VOLUME_LEVEL5_MIN_RVOL=0 ENTRY_GATE_ENABLED=false python3 -u slot_engine_offline_testing.py --strategy <KEY>   --strategy-dir testing_strategies --start-index 0 --max-bars 0
```
Runs ~7-8 min for 524k bars. Results under `sim/results/`.
Eligibility for active pool: ≥20 closed trades, positive return, WR ≥ 60%,
PF ≥ 1.30, max DD ≤ 15% (one-year isolated run).

## Monitoring
- Watch `logs/sub_debug.log` for `NO_CANDIDATE` / `REACHES_CANDIDATE_FOR` /
  `FUNNEL_FAIL` / `SUB_VOLUME_*`.
- Confirm swing entries fire (`SWING_OPEN`) and exits work
  (`SWING_EXIT`, SL/TP, max-hold, trend-fade).
- Compare swing vs sub-market PnL over several days.
- Rotate/truncate `logs/sub_debug.log` (unbounded append-only).

## Live-readiness verdict
Paper/Dry Run only. Reassess live readiness after a meaningful paper sample.
