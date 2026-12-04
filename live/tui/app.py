"""V14 Textual board: a read-only, fail-open sidecar for the live engine."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from typing import Any

from rich.text import Text
from rich.markup import escape
from textual.app import App, ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import DataTable, Footer, Header, Static, TabbedContent, TabPane

from .client import DEFAULT_SOCKET, request, snapshot


def _money(value: Any, signed: bool = False, digits: int = 2) -> str:
    try:
        number = float(value)
    except Exception:
        number = 0.0
    return f"${number:+,.{digits}f}" if signed else f"${number:,.{digits}f}"


def _pct(value: Any, signed: bool = True) -> str:
    try:
        number = float(value)
    except Exception:
        number = 0.0
    return f"{number:+.2f}%" if signed else f"{number:.2f}%"


def _plain(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _markup(value: Any) -> str:
    """Escape untrusted strategy/gate text before inserting it into markup."""
    return escape(_plain(value))


def _kv(label: str, value: str) -> str:
    """Render a fixed-width label so values line up across summary panels."""
    return f"[#738794]{label:<7}[/] {value}"


def _align(label: str, width: int, align: str) -> str:
    """Pad table headers to the same alignment as their cells."""
    width = max(1, int(width))
    if align == "right":
        return label.rjust(width)
    if align == "center":
        return label.center(width)
    return label.ljust(width)


SLOT_COLUMNS = (
    ("SLOT", 8, "left"), ("CLASS", 11, "left"), ("STATE", 8, "center"),
    ("STRATEGY", 18, "left"), ("SIZE", 8, "right"), ("ENTRY", 11, "right"),
    ("PNL", 16, "right"), ("R", 7, "right"), ("SL", 11, "right"),
    ("TP1", 11, "right"), ("TP2", 11, "right"), ("AGE", 6, "right"),
    ("STAGE", 9, "center"), ("BE", 4, "center"), ("T1", 4, "center"),
)

STRATEGY_COLUMNS = (
    ("ON", 3, "center"), ("KEY", 20, "left"), ("TIER", 4, "center"),
    ("TF", 4, "center"), ("NAME", 25, "left"), ("WR", 7, "right"),
    ("DD", 7, "right"), ("FREQ", 6, "right"), ("R", 10, "center"),
    ("PROX", 10, "right"), ("STATE", 9, "center"), ("WEIGHT", 6, "right"),
    ("LIVE", 6, "right"), ("LIVE PNL", 12, "right"), ("NOTE", 24, "left"),
)


class Panel(VerticalScroll):
    def __init__(self, title: str, *, id: str) -> None:
        super().__init__(id=id, classes="panel")
        self.border_title = title


class Board(App):
    TITLE = "V14 APEX"
    SUB_TITLE = "Trading Board"
    CSS_PATH = "board.tcss"
    BINDINGS = [
        ("q", "quit", "Quit"),
        ("r", "refresh", "Refresh"),
        ("g", "strategy_desk", "Strategies"),
        ("x", "close_broker", "Close all"),
        ("1", "close_slot(1)", "Slot 1"),
        ("2", "close_slot(2)", "Slot 2"),
        ("3", "close_slot(3)", "Slot 3"),
        ("4", "close_slot(4)", "Slot 4"),
        ("5", "close_slot(5)", "Slot 5"),
        ("6", "close_slot(6)", "Slot 6"),
        ("7", "close_slot(7)", "Slot 7"),
        ("l", "close_long", "Long slot"),
    ]

    def __init__(self, sock_path: str = DEFAULT_SOCKET, interval: float = 1.0) -> None:
        super().__init__()
        self.sock_path = sock_path
        self.interval = max(0.25, float(interval))
        self.last_snapshot: dict[str, Any] = {}
        self.last_error = "connecting to engine"

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with VerticalScroll(id="board"):
            with Panel("◈ SYSTEM OVERVIEW", id="overview"):
                with Horizontal(id="overview-cols"):
                    yield Static("", id="market-text", classes="summary-cell")
                    yield Static("", id="capital-text", classes="summary-cell")
                    yield Static("", id="status-text", classes="summary-cell")
            with Panel("◉ STRATEGY DESK", id="strategies"):
                pass
            with TabbedContent(id="details", initial="tab-slots"):
                with TabPane("▤ SLOTS", id="tab-slots"):
                    yield Panel("▤ SLOT LEDGER", id="slots")
                with TabPane("⚑ GATES", id="tab-gates"):
                    yield Panel("⚑ GATE DETAILS", id="gates")
                with TabPane("◷ EVENTS", id="tab-events"):
                    yield Panel("◷ EVENT STREAM", id="events")
        yield Static("", id="footerbar")
        yield Footer()

    def on_mount(self) -> None:
        self._build_tables()
        self.set_interval(self.interval, self.refresh_snapshot)
        self.refresh_snapshot()

    def _build_tables(self) -> None:
        for panel_id in ("gates", "events"):
            self.query_one(f"#{panel_id}", Panel).mount(
                Static("", id=f"{panel_id}-text"))
        slots = self.query_one("#slots", Panel)
        table = DataTable(id="slot-table", zebra_stripes=True, show_cursor=True)
        for label, width, align in SLOT_COLUMNS:
            table.add_column(_align(label, width, align), key=label, width=width)
        slots.mount(table)

        strategies = self.query_one("#strategies", Panel)
        strategy_table = DataTable(id="strategy-table", zebra_stripes=True,
                                   show_cursor=True)
        for label, width, align in STRATEGY_COLUMNS:
            strategy_table.add_column(_align(label, width, align), key=label,
                                      width=width)
        strategies.mount(strategy_table)
        self.set_interval(1.0, self._update_clock)

    def _update_clock(self) -> None:
        data = self.last_snapshot
        if not data:
            return
        self._render_footer(data)

    def _query_text(self, widget_id: str, value: Any) -> None:
        try:
            widget = self.query_one(f"#{widget_id}-text", Static)
        except Exception:
            widget = self.query_one(f"#{widget_id}", Static)
        widget.update(value)

    def refresh_snapshot(self) -> None:
        data = snapshot(self.sock_path)
        if data.get("status") != "ok":
            self.last_error = str(data.get("message", "engine unavailable"))
            self._render_offline()
            return
        self.last_snapshot = data
        self.last_error = ""
        try:
            self._render(data)
        except Exception as exc:
            self.last_error = f"render error: {exc}"
            self._render_offline()

    def _render_offline(self) -> None:
        age = ""
        if self.last_snapshot:
            age = (f"\n\nLast successful snapshot: "
                   f"{datetime.fromtimestamp(self.last_snapshot.get('timestamp', 0), timezone.utc):%Y-%m-%d %H:%M:%S} UTC")
        self._query_text("market", Text.from_markup(
            f"[bold #ef6b6b]ENGINE LINK LOST[/]\n{self.last_error}{age}"))
        self._query_text("footerbar", Text.from_markup(
            f"[#ef6b6b]OFFLINE[/]  {self.last_error}   "
            "[#738794]R retry · Q quit[/]"))
        self.sub_title = "LINK LOST"

    def _render(self, data: dict[str, Any]) -> None:
        self.sub_title = f"{data.get('market', '?')} | {data.get('engine_version', '?')}"
        self._render_market(data)
        self._render_capital(data)
        self._render_status(data)
        self._render_gates(data)
        self._render_slots(data)
        self._render_strategies(data)
        self._render_events(data)
        self._render_footer(data)

    def _render_market(self, data: dict[str, Any]) -> None:
        price = float(data.get("price") or 0.0)
        vwap = float(data.get("vwap") or 0.0)
        vwap_diff = ((price / vwap - 1.0) * 100.0) if vwap > 0 else 0.0
        price_col = "#8fd7ff"
        vwap_col = "#54d18c" if vwap_diff >= 0 else "#ef6b6b"
        rsi = float(data.get("rsi_1h") or 0)
        rsi_col = "#ef6b6b" if rsi <= 20 or rsi > 70 else "#e2b34b" if rsi <= 30 else "#54d18c"
        lines = [
            f"[bold {price_col}]{_money(price)}[/]   [#738794]VWAP[/] {_money(vwap)} "
            f"[{vwap_col}]{_pct(vwap_diff)}[/]",
            _kv("RSI", f"[{rsi_col}]{rsi:.1f}[/]") + "  " +
            _kv("ATR", _money(data.get('atr_1h'))) + "  " +
            _kv("ADX", f"{float(data.get('adx_1h') or 0):.1f}"),
            _kv("STATE", f"M{data.get('market_state', 0)}") + "  " +
            _kv("LATCH", "YES" if data.get('rsi_extreme_seen') else "no") + "  " +
            _kv("MODE", "DRY" if data.get('dry_run') else "LIVE"),
            _kv("RSI", f"[#8fd7ff]{_markup(data.get('rsi_mode')) or 'normal'}[/] "
                       f"{_markup(data.get('rsi_reason')) or 'no override'}"),
            _kv("BUILD", _markup(data.get('build_date')) or "—"),
        ]
        lines.extend(self._chart_lines(data))
        self._query_text("market", Text.from_markup("\n".join(lines)))

    def _render_capital(self, data: dict[str, Any]) -> None:
        totals = data.get("totals") or {}
        equity = float(data.get("equity") or 0.0)
        realized = float(totals.get("realized") or 0.0)
        daily = float(totals.get("daily") or 0.0)
        upnl = float(totals.get("upnl") or 0.0)
        closed = int(totals.get("closed_trades") or 0)
        wins = int(totals.get("win_trades") or 0)
        wr = wins / closed * 100.0 if closed else 0.0
        start = float(data.get("start_equity") or 0.0)
        realized_pct = realized / start * 100.0 if data.get("start_equity_set") and start else 0.0
        notional = float(totals.get("notional") or 0.0)
        max_notional = float(totals.get("max_notional") or 0.0)
        util = float(totals.get("notional_util_pct") or 0.0)
        def col(value: float) -> str:
            return "#54d18c" if value >= 0 else "#ef6b6b"
        lines = [
            f"[bold #8fd7ff]{_money(equity)}[/]  [#738794]free[/] {_money(data.get('free_margin'))}",
            _kv("REAL", f"[{col(realized)}]{_money(realized, True)} ({_pct(realized_pct)})[/]"),
            _kv("TODAY", f"[{col(daily)}]{_money(daily, True)}[/]") + "  " +
            _kv("UPNL", f"[{col(upnl)}]{_money(upnl, True)}[/]"),
            _kv("WIN", f"{wr:.1f}% ({wins}/{closed})"),
            _kv("START", _money(start)),
            _kv("NOTION", f"{_money(notional)}/{_money(max_notional)} {util:.0f}%"),
            _kv("MARGIN", _money(totals.get('margin'))),
        ]
        self._query_text("capital", Text.from_markup("\n".join(lines)))

    def _render_status(self, data: dict[str, Any]) -> None:
        funnel = data.get("funnel") or {}
        score = sum(bool(funnel.get(k)) for k in ("candle", "sweep", "volume", "m15"))
        steps = " ".join(
            f"{label}{'✓' if funnel.get(key) else '·'}"
            for label, key in (("C", "candle"), ("S", "sweep"), ("V", "volume"), ("15m", "m15"))
        )
        macro = "#54d18c" if data.get("macro_pass") else "#e2b34b"
        gate = "#54d18c" if data.get("entry_gate_ok") else "#ef6b6b"
        waiting = list(data.get("waiting") or [])
        wait_text = ", ".join(_plain(item.get("strat", item)) for item in waiting) or "none"
        long_data = data.get("long") or {}
        lines = [
            _kv("MACRO", f"[{macro}]{'OPEN' if data.get('macro_pass') else 'FILTERED'}[/]") + "  " +
            _kv("ENTRY", f"[{gate}]{'PASS' if data.get('entry_gate_ok') else 'BLOCK'}[/]"),
            _kv("FUNNEL", f"{score}/4 {steps}"),
            _kv("GATE", f"[#ef6b6b]{_markup(data.get('entry_gate_reason')) or 'all filters pass'}[/]"),
            _kv("LONG", "ACTIVE" if data.get('long_active') else "STANDBY") + "  " +
            _kv("OPEN", str(data.get('occupied_count', 0))),
            _kv("WAIT", f"{len(waiting)}  {wait_text}"),
            _kv("LPNL", _money(long_data.get('upnl'), True)),
            _kv("KEYS", "R refresh · G strategies · X broker · Q quit"),
        ]
        self._query_text("status", Text.from_markup("\n".join(lines)))

    def _chart_lines(self, data: dict[str, Any]) -> list[str]:
        candles = data.get("chart") or []
        rows = [row for row in candles if len(row) >= 4]
        if not rows:
            return [_kv("CHART", "waiting for 1H candles")]
        highs = [float(row[1]) for row in rows]
        lows = [float(row[2]) for row in rows]
        closes = [float(row[3]) for row in rows]
        high, low, last = max(highs), min(lows), closes[-1]
        glyphs = "".join("🟩" if row[3] >= row[0] else "🟥" for row in rows[-24:])
        change = (last / closes[0] - 1.0) * 100.0 if closes[0] else 0.0
        change_col = "#54d18c" if change >= 0 else "#ef6b6b"
        return [
            _kv("CHART", f"{len(rows)} × 1H  H {_money(high)}  L {_money(low)}  "
                         f"last [bold #8fd7ff]{_money(last)}[/] [{change_col}]{_pct(change)}[/]"),
            glyphs,
            _kv("RANGE", _money(high - low)),
        ]

    def _render_gates(self, data: dict[str, Any]) -> None:
        funnel = data.get("funnel") or {}
        score = sum(bool(funnel.get(k)) for k in ("candle", "sweep", "volume", "m15"))
        steps = " ".join(
            f"{label}{'✓' if funnel.get(key) else '·'}"
            for label, key in (("C", "candle"), ("S", "sweep"), ("V", "volume"), ("15m", "m15"))
        )
        macro = "#54d18c" if data.get("macro_pass") else "#e2b34b"
        gate = "#54d18c" if data.get("entry_gate_ok") else "#ef6b6b"
        lines = [
            f"[#738794]MACRO[/] [{macro}]{'OPEN' if data.get('macro_pass') else 'FILTERED'}[/]  "
            f"[#738794]ENTRY[/] [{gate}]{'PASS' if data.get('entry_gate_ok') else 'BLOCK'}[/]  "
            f"[#738794]FUNNEL[/] {score}/4 {steps}",
            f"[#ef6b6b]{_markup(data.get('entry_gate_reason')) or 'all filters pass'}[/]",
            "",
            "[bold #8fd7ff]BLOCK REASONS[/]",
        ]
        reasons = list(data.get("macro_reasons") or [])
        lines.extend(f"[#e2b34b]•[/] {_markup(reason)}" for reason in reasons) if reasons else lines.append("  [#54d18c]none[/]")
        safeguards = list(data.get("safeguard_reasons") or [])
        if safeguards:
            lines.append("[#738794]SAFEGUARD[/]")
            lines.extend(f"[#e2b34b]•[/] {_markup(reason)}" for reason in safeguards)
        invalidation = list(data.get("invalidation_reasons") or [])
        if invalidation:
            lines.append("[#738794]INVALIDATION[/]")
            lines.extend(f"[#ef6b6b]•[/] {_markup(reason)}" for reason in invalidation)
        self._query_text("gates", Text.from_markup("\n".join(lines)))

    def _render_slots(self, data: dict[str, Any]) -> None:
        try:
            table = self.query_one("#slot-table", DataTable)
        except Exception:
            return
        table.clear()
        price = float(data.get("price") or 0.0)
        for slot in data.get("slots") or []:
            occupied = bool(slot.get("occupied"))
            long_slot = bool(slot.get("long"))
            if occupied:
                state = "OPEN"
                strategy = _plain(slot.get("strategy"))
                pnl = float(slot.get("pnl_pct") or 0.0)
                r_mult = float(slot.get("r_mult") or 0.0)
                pnl_text = f"{_pct(pnl)} {_money(slot.get('pnl_usd'), True)}"
                if long_slot:
                    pnl_text = f"{_pct(pnl)} {_money(slot.get('pnl_usd'), True)}"
                r_text = f"{r_mult:+.2f}R" if not long_slot else "—"
                entry = _money(slot.get("entry"))
                sl = _money(slot.get("sl"))
                tp1 = "HIT" if slot.get("tp1_hit") else _money(slot.get("tp1"))
                tp2 = _money(slot.get("tp") if long_slot else slot.get("tp2"))
                age = f"{float(slot.get('age_min') or 0):.0f}m"
                be = "YES" if slot.get("be_active") else "no"
            else:
                state = "LIQUID"
                strategy = "reserved long only" if long_slot else "—"
                pnl_text = r_text = age = "—"
                entry = sl = tp1 = tp2 = "—"
                be = "—"
            class_name = "LONG 1x" if long_slot else f"{slot.get('conviction', '')} {float(slot.get('max_lev') or 0):.0f}x"
            stage = ("LONG" if long_slot else
                     ("1x PROBE" if int(slot.get("stage") or 0) == 1 else "FULL" if occupied else "—"))
            table.add_row(
                f"SLOT-{int(slot.get('slot_no') or 0):02d}", class_name, state, strategy,
                f"{float(slot.get('size') or 0):.2f}", entry,
                pnl_text, r_text, sl, tp1, tp2, age, stage, be,
                "YES" if slot.get("tp1_hit") else "no",
            )
            try:
                row_key = table.last_row_key
                if occupied:
                    table.update_cell(row_key, "STATE", Text(state, style="bold #e2b34b"))
                    if float(slot.get("pnl_pct") or 0.0) >= 0:
                        table.update_cell(row_key, "PNL", Text(pnl_text, style="#54d18c"))
                    else:
                        table.update_cell(row_key, "PNL", Text(pnl_text, style="#ef6b6b"))
            except Exception:
                pass

    def _render_strategies(self, data: dict[str, Any]) -> None:
        try:
            table = self.query_one("#strategy-table", DataTable)
        except Exception:
            return
        table.clear()
        for row in data.get("strategies") or []:
            proximity = float(row.get("proximity_pct") or -100.0)
            if row.get("in_position"):
                state = "OPEN"
            elif row.get("paused"):
                state = "PAUSED"
            elif row.get("enabled"):
                state = "ARMED" if proximity >= 0 else "IDLE"
            else:
                state = "OFF"
            freq = row.get("annual_trades")
            note = _plain(row.get("margin_reject")) or (
                "reduced" if row.get("reduced") else "")
            table.add_row(
                "ON" if row.get("enabled") else "OFF",
                _plain(row.get("key")), f"T{row.get('tier', '?')}",
                _plain(row.get("timeframe")), _plain(row.get("name")),
                f"{float(row.get('win_rate') or 0):.1f}%",
                f"{float(row.get('max_dd') or 0):.1f}%",
                "n/a" if freq is None else str(freq),
                f"{float(row.get('tp1_r') or 0):.1f}/{float(row.get('tp2_r') or 0):.1f}",
                f"{proximity:+.1f}%", state, str(row.get("weight", "")),
                str(row.get("live_closed_trades", 0)),
                _money(row.get("live_realized_pnl"), True), note,
            )
            try:
                row_key = table.last_row_key
                on_style = "#54d18c" if row.get("enabled") else "#ef6b6b"
                table.update_cell(row_key, "ON", Text("ON" if row.get("enabled") else "OFF",
                                                      style=f"bold {on_style}"))
                if state == "OPEN":
                    table.update_cell(row_key, "STATE", Text(state, style="bold #e2b34b"))
                elif state in ("ARMED", "IDLE"):
                    table.update_cell(row_key, "STATE", Text(state, style="#61c7ff"))
            except Exception:
                pass

    def _render_events(self, data: dict[str, Any]) -> None:
        events = list(data.get("events") or [])
        text = "\n".join(events[-80:]) if events else "no events yet"
        self._query_text("events", Text.from_ansi(text))

    def _render_footer(self, data: dict[str, Any]) -> None:
        stamp = datetime.fromtimestamp(float(data.get("timestamp") or 0), timezone.utc)
        self._query_text("footerbar", Text.from_markup(
            f"[#738794]{stamp:%H:%M:%S} UTC[/]  [#54d18c]● live[/]  "
            f"[bold]{_markup(data.get('engine_version'))}[/]  "
            f"[#738794]{'DRY RUN' if data.get('dry_run') else 'LIVE'} · {_markup(data.get('market'))}[/]  "
            "[#738794]R refresh  G strategies  X close broker  1-7 close slot  Q quit[/]"))

    def action_refresh(self) -> None:
        self.refresh_snapshot()

    def action_strategy_desk(self) -> None:
        try:
            self.query_one("#strategy-table", DataTable).focus()
        except Exception:
            pass

    def _send(self, action: str, **payload: Any) -> None:
        response = request(action, sock_path=self.sock_path, **payload)
        message = str(response.get("message", response.get("status", "")))
        self.notify(message, severity="warning" if response.get("status") in
                    ("error", "pending_confirmation") else "information")
        self.refresh_snapshot()

    def action_close_slot(self, slot: int) -> None:
        self._send("close_slot", slot=slot)

    def action_close_long(self) -> None:
        self._send("close_long")

    def action_close_broker(self) -> None:
        self._send("close_broker")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="V14 Textual trading board")
    parser.add_argument("--socket", default=DEFAULT_SOCKET)
    parser.add_argument("--interval", type=float, default=1.0)
    args = parser.parse_args(argv)
    Board(sock_path=args.socket, interval=args.interval).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
