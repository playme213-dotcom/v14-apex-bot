"""V14 Textual board: a read-only, fail-open sidecar for the live engine."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rich.text import Text
from rich.markup import escape
from textual import events
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.coordinate import Coordinate
from textual.screen import ModalScreen
from textual.widgets import (Button, Checkbox, DataTable, Header, Input,
                             Static, Select, TabbedContent, TabPane)

from .client import DEFAULT_SOCKET, mode_request, request, snapshot


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _version_parts(value: Any) -> tuple[int, ...]:
    """Parse dotted release labels while ignoring non-numeric decoration."""
    return tuple(int(part) for part in re.findall(r"\d+", str(value)))


def _is_newer_version(installed: Any, running: Any) -> bool:
    """Return True only for a valid release newer than the running board."""
    current = _version_parts(running)
    candidate = _version_parts(installed)
    if not current or not candidate:
        return False
    width = max(len(current), len(candidate))
    current += (0,) * (width - len(current))
    candidate += (0,) * (width - len(candidate))
    return candidate > current


def _money(value: Any, signed: bool = False, digits: int = 2) -> str:
    try:
        number = float(value)
    except Exception:
        number = 0.0
    return f"${number:+,.{digits}f}" if signed else f"${number:,.{digits}f}"


def _pct(value: Any, signed: bool = True, digits: int = 2) -> str:
    try:
        number = float(value)
    except Exception:
        number = 0.0
    return f"{number:+.{digits}f}%" if signed else f"{number:.{digits}f}%"


def _plain(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _markup(value: Any) -> str:
    """Escape untrusted strategy/gate text before inserting it into markup."""
    return escape(_plain(value))


def _kv(label: str, value: str) -> str:
    """Render a fixed-width label so values line up across summary panels."""
    return f"[#738794]{label:<7}[/] {value}"


def _sub_slot_label(slot_no: Any) -> str:
    """Display the compact sub sleeves by their locked category name.

    Internally they stay at 11-13 so they never collide with the main slots;
    the board and logs show the category (metals / company / altcoins_memecoins)
    so the operator sees which sleeve belongs to which category lock.
    """
    try:
        number = int(slot_no)
    except (TypeError, ValueError):
        return str(slot_no)
    return {11: "metals", 12: "company", 13: "altcoins_memecoins"}.get(
        number, f"SUB-{number - 10 if number >= 11 else number:02d}")


def _slot_entry_notional(slot: dict[str, Any], occupied: bool = True) -> float:
    """Return entry notional for a main or sub slot snapshot row."""
    if not occupied:
        return 0.0
    explicit = _number(slot.get("notional"), 0.0)
    if explicit > 0:
        return explicit
    entry = _number(slot.get("entry") or slot.get("entry_price"), 0.0)
    size = _number(slot.get("size"), 0.0)
    contract_size = _number(slot.get("contract_size"), 1.0) or 1.0
    return max(0.0, entry * size * contract_size)


def _slot_notional_text(slot: dict[str, Any], occupied: bool = True) -> str:
    value = _slot_entry_notional(slot, occupied)
    return _money(value, digits=0) if value > 0 else "—"


def _slot_vote_text(slot: dict[str, Any], occupied: bool = True) -> str:
    """Show Governor base, vote target, ladder plan, and filled leverage."""
    if not occupied:
        return "—"
    base = _number(slot.get("governor_base_leverage"), 0.0)
    target = _number(slot.get("vote_target_leverage"), 0.0)
    entry = _number(slot.get("vote_leverage_at_entry"), 0.0)
    effective = _number(slot.get("lev"), 0.0)
    if effective <= 0:
        effective = _number(
            slot.get("entry_lev") or slot.get("leverage"), 0.0)
    planned = max(entry, _number(slot.get("vote_leverage_peak"), 0.0))
    if planned <= 0:
        planned = effective
    if base <= 0 and target <= 0 and planned <= 0 and effective <= 0:
        return "—"

    def fmt(value: float) -> str:
        return f"{value:.2f}".rstrip("0").rstrip(".")

    if base <= 0 and target <= 0 and planned == effective:
        return f"{fmt(effective)}x"

    parts = [fmt(value) for value in (base, target, planned, effective)
             if value > 0]
    return f"{'/'.join(parts)}x"


def _slot_chunks_text(slot: dict[str, Any]) -> str:
    """Show ladder progress against the affordable pair-floor ceiling."""
    try:
        index = int(float(slot.get("ladder_chunk_index", 0) or 0))
        total = int(float(slot.get("ladder_total_chunks", 0) or 0))
        affordable = int(float(slot.get("ladder_max_chunks", 0) or 0))
    except (TypeError, ValueError):
        return "—"
    maximum = max(affordable, total)
    return f"{index}/{maximum}" if maximum > 0 else "—"


def _sub_slot_leverage_text(slot: dict[str, Any],
                            occupied: bool = True) -> str:
    """Show active SUB leverage and the GREEN scale cap when they differ."""
    if not occupied:
        return "—"
    entry = _number(slot.get("entry_lev") or slot.get("leverage"), 0.0)
    cap = _number(slot.get("entry_cap") or slot.get("governor_leverage"), 0.0)
    if entry <= 0:
        return "—"
    if cap > entry + 0.05:
        return f"{entry:g}/{cap:g}x"
    return f"{entry:g}x"


def _sub_training_line(sm: dict[str, Any]) -> str:
    """One-line TRAINED / TRAINING / MISSING summary for SUB markets."""
    train = sm.get("training") or {}
    if not train or not train.get("enabled"):
        return ""
    days = int(train.get("days", 31) or 31)
    gate = "ON" if train.get("require") else "OFF"
    statuses = train.get("markets") or {}
    badges = []
    for market, row in statuses.items():
        status = str((row or {}).get("status") or "untrained")
        short = str(market).split("/")[0]
        if status == "trained":
            badges.append(f"[{STATUS_BLUE}]{short} ✓[/]")
        elif status == "training":
            badges.append(f"[{STATUS_WHITE}]{short} …[/]")
        elif status in ("failed", "interrupted"):
            badges.append(f"[{STATUS_RED}]{short} ![/]")
        else:
            badges.append(f"[#738794]{short} ·[/]")
    active = [str(item).split("/")[0] for item in (train.get("active") or [])]
    head = f"[#738794]TRAIN[/] {days}d [#738794]GATE[/] {gate}"
    if active:
        head += f"  [{STATUS_WHITE}]TRAINING {', '.join(active)}[/]"
    if badges:
        head += "  " + "  ".join(badges)
    else:
        head += "  [#738794]no SUB market selected[/]"
    priors = sm.get("sol_priors") or {}
    if priors.get("loaded"):
        cells = priors.get("cells") or {}
        head += (f"  [#738794]SOL PRIORS[/] {len(cells)} cells"
                 f"/{int(priors.get('trades', 0) or 0)} trades")
    return head


def _align(label: str, width: int, align: str) -> str:
    """Pad a table cell with a visible left gutter inside its fixed width."""
    width = max(1, int(width))
    if width == 1:
        return label[:1]
    content_width = width - 1
    if align == "right":
        content = label.rjust(content_width)
    elif align == "center":
        content = label.center(content_width)
    else:
        content = label.ljust(content_width)
    return " " + content


def _cell(value: Any, width: int, align: str) -> str:
    """Pad a table cell exactly like its header so columns stay aligned."""
    width = max(1, int(width))
    text = _plain(value)
    content_width = width - 1
    if len(text) > content_width:
        text = (text[:max(0, content_width - 1)] + "…"
                if content_width > 1 else text[:content_width])
    return _align(text, width, align)


# 8 rising shades of green; candle range/volume drives both height and shade.
CHART_BLOCKS = "▁▂▃▄▅▆▇█"
# Normal candles render bright; long (tall) candles darken, short candles lighten.
# Index 0 = lightest (short candle), index 3-4 = brightest (normal), index 7 = darkest (long candle).
# Chart uses the same 3-color palette: blue for up, red for down.
CHART_GREEN = "#5aa9ff"   # up candles = blue
CHART_RED = "#ff5c5c"     # down candles = red

# Strict 3-color status palette for gates/filters/regime: blue / white / red.
#   BLUE  = healthy / allowed / open
#   WHITE = neutral / standby / warming up
#   RED   = blocked / adverse / caution
STATUS_BLUE = "#5aa9ff"
STATUS_WHITE = "#e6edf3"
STATUS_RED = "#ef6b6b"
STATUS_ORANGE = "#f0a020"
STATUS_GREEN = "#58d68d"


def _phase_light_line(light: str) -> str:
    """Render the hard RED -> ORANGE -> GREEN entry/scale sequence."""
    active = str(light or "RED").strip().upper()
    palette = {
        "RED": STATUS_RED,
        "ORANGE": STATUS_ORANGE,
        "GREEN": STATUS_GREEN,
    }
    if active not in palette:
        active = "RED"
    parts = []
    for stage in ("RED", "ORANGE", "GREEN"):
        if stage == active:
            parts.append(f"[bold {palette[stage]}]● {stage}[/]")
        else:
            parts.append(f"[#738794]○ {stage}[/]")
    return "  ".join(parts)


def _phase_light_status(entry_allowed: bool = False,
                        scale_allowed: bool = False,
                        permission_allowed: bool | None = None) -> tuple[str, str]:
    """Return the trading permission attached to the current lamp."""
    permitted = entry_allowed if permission_allowed is None else bool(permission_allowed)
    if permitted and scale_allowed:
        return "ENTRY + SCALE", STATUS_GREEN
    if scale_allowed:
        return "SCALE-IN", STATUS_GREEN
    if permitted and not entry_allowed:
        return "ENTRY ALLOWED", STATUS_GREEN
    if entry_allowed:
        return "1x ENTRY", STATUS_ORANGE
    return "NO TRADE", STATUS_RED


def _phase_kdj_line(payload: dict[str, Any], prefix: str = "kdj_") -> str:
    """Render causal KDJ evidence beside the phase traffic light."""
    data = payload if isinstance(payload, dict) else {}
    state = str(data.get(f"{prefix}state") or "NO_DATA").strip().upper()
    j_raw = data.get(f"{prefix}j")
    try:
        j_value = float(j_raw)
    except (TypeError, ValueError):
        j_value = float("nan")
    if j_value != j_value:
        return "[#738794]KDJ[/] [white]NO DATA[/]"
    try:
        slope = float(data.get(f"{prefix}slope") or 0.0)
    except (TypeError, ValueError):
        slope = 0.0
    direction = "FALLING" if slope < -0.25 else (
        "RISING" if slope > 0.25 else "FLAT")
    if bool(data.get(f"{prefix}exhaustion")) or state == "BEAR_EXHAUSTION":
        verdict, color = "BEAR EXHAUSTION", STATUS_RED
    elif bool(data.get(f"{prefix}continuation")):
        verdict, color = "CONTINUATION", STATUS_GREEN
    elif state == "BULL_PRESSURE":
        verdict, color = "BULL PRESSURE", STATUS_RED
    else:
        verdict, color = "NO EDGE", STATUS_WHITE
    return (f"[#738794]KDJ[/] J {j_value:.1f} {direction} "
            f"[{color}]{verdict}[/]")


def _phase_atr_spike_line(payload: dict[str, Any], prefix: str = "atr_") -> str:
    """Render causal 15m ATR-spike evidence beside the phase traffic light.

    Shows the spike direction as Up (long-biased price move) or Down
    (short-biased price move) with magnitude vs the trailing ATR average.
    """
    data = payload if isinstance(payload, dict) else {}
    state = str(data.get(f"{prefix}state") or "NO_DATA").strip().upper()
    spiked = bool(data.get(f"{prefix}spike", False))
    direction = str(data.get(f"{prefix}direction") or "neutral").strip().lower()
    magnitude = data.get(f"{prefix}magnitude")
    atr_pct = data.get(f"{prefix}atr_pct")

    try:
        mag = float(magnitude)
    except (TypeError, ValueError):
        mag = 0.0
    try:
        pct = float(atr_pct)
    except (TypeError, ValueError):
        pct = 0.0

    slope_pct = data.get("atr_slope_pct")
    slope_stiff = bool(data.get("atr_slope_stiff", False))
    try:
        slope = float(slope_pct)
    except (TypeError, ValueError):
        slope = 0.0
    if state == "NO_DATA":
        return "[#738794]ATR SPIKE[/] [white]NO DATA[/]"

    if direction == "long":
        arrow = "[#58d68d]▲[/]"
        verdict = "UP"
        color = STATUS_GREEN
    elif direction == "short":
        arrow = "[#ef6b6b]▼[/]"
        verdict = "DOWN"
        color = STATUS_RED
    else:
        arrow = "[#738794]─[/]"
        verdict = "NEUTRAL"
        color = STATUS_WHITE

    tag = "SPIKE" if spiked else "watch"
    stiff_tag = "stiff" if slope_stiff else "flat"
    if state == "ATR_SPIKE":
        tag_color = STATUS_RED if direction == "short" else STATUS_GREEN
    elif state == "ATR_ELEVATED":
        tag_color = STATUS_ORANGE
    else:
        tag_color = STATUS_WHITE

    return (f"[#738794]ATR SPIKE[/] {arrow} [{color}]{verdict}[/] "
            f"[{tag_color}]{tag}[/] "
            f"({mag:.2f}x avg · {pct:.2f}% · slope {slope:+.2f}% {stiff_tag})")


def _rotating_phase_view(sub_market: dict[str, Any], *,
                         now: float | None = None) -> tuple[
                             dict[str, Any] | None, int, int]:
    """Select the active SUB phase view and rotate each configured interval."""
    payload = sub_market if isinstance(sub_market, dict) else {}
    views = [row for row in (payload.get("phase_views") or [])
             if isinstance(row, dict)]
    if not views:
        return None, 0, 0
    try:
        interval = max(0.25, float(
            payload.get("phase_view_interval_sec", 3.0) or 3.0))
    except (TypeError, ValueError):
        interval = 3.0
    current = time.monotonic() if now is None else float(now)
    index = int(current // interval) % len(views)
    return views[index], index, len(views)


def _sub_direction_summary(sub_market: dict[str, Any],
                           view: dict[str, Any] | None = None) -> tuple[str, str]:
    """Return the configured SUB direction mode and the displayed side."""
    payload = sub_market if isinstance(sub_market, dict) else {}
    mode = str(payload.get("direction_mode") or "short").strip().lower()
    if mode not in ("short", "long", "both"):
        mode = "short"
    mode_label = {"short": "SHORT ONLY", "long": "LONG ONLY",
                  "both": "BOTH"}[mode]
    if mode != "both":
        return mode_label, mode.upper()
    side = ""
    if isinstance(view, dict):
        side = str(view.get("side") or "").strip().lower()
    if side not in ("short", "long"):
        side = str(payload.get("picked_side") or "").strip().lower()
    side_label = side.upper() if side in ("short", "long") else "AUTO"
    if isinstance(view, dict) and view.get("active") and side_label != "AUTO":
        side_label += " OPEN"
    return mode_label, side_label


def _chart_markup(rows: list[list[Any]]) -> str:
    """Render up to one day of 1H candles with range-scaled height.

    Color is strictly bright green (up) or bright red (down). Block height is
    scaled purely by each candle's price range relative to the largest range in
    the latest 24 candles (24 hours = one day).
    """
    visible = rows[-24:]
    ranges = [max(0.0, _number(row[1]) - _number(row[2])) for row in visible]
    largest = max(ranges, default=0.0)
    cells = []
    for row, candle_range in zip(visible, ranges):
        level = min(len(CHART_BLOCKS) - 1, max(0, int(round(candle_range / largest * 7)))) if largest > 0 else 0
        color = CHART_GREEN if _number(row[3]) >= _number(row[0]) else CHART_RED
        cells.append(f"[{color}]{CHART_BLOCKS[level]}[/]")
    return "".join(cells)


def _chart_plot(rows: list[list[Any]], height: int = 7,
                width: int = 48) -> list[str]:
    """Render 24 1H candles as tall vertical bars for the chart panel.

    Bars occupy two columns each for a wider, denser chart. Color is strictly
    bright green (up) or bright red (down). Bar height is scaled purely by
    each candle's price range relative to the largest range in the latest
    24 candles. ``width`` is the panel's usable columns: the newest candles
    are kept and older bars are dropped instead of wrapping the panel.
    """
    visible = rows[-24:]
    if not visible:
        return []
    # Two cells per candle; never emit more than the panel can show.
    per_bar = 2
    slots = max(1, int(width) // per_bar)
    visible = visible[-slots:]
    ranges = [max(0.0, _number(row[1]) - _number(row[2])) for row in visible]
    largest = max(ranges, default=0.0)
    levels = []
    for candle_range in ranges:
        level = min(len(CHART_BLOCKS) - 1,
                    max(0, int(round(candle_range / largest * 7)))) if largest > 0 else 0
        levels.append(level)
    bars = []
    for row, level in zip(visible, levels):
        color = CHART_GREEN if _number(row[3]) >= _number(row[0]) else CHART_RED
        # At least one cell so even a quiet candle is visible.
        bar_height = max(1, int(round((level + 1) / 8.0 * height)))
        bars.append((color, bar_height))
    lines = []
    for line_index in range(height - 1, -1, -1):
        line = []
        for color, bar_height in bars:
            line.append(f"[{color}]██[/]" if line_index < bar_height else "  ")
        lines.append("".join(line).rstrip())
    return lines


BOOK_DEPTH_LEVELS = 11


def _book_depth_lines(data: dict[str, Any], market: str = "SOL", rows: int = 27) -> list[str]:
    """Render book ladder as labelled ASK (red) then BID (green) blocks."""
    rows = max(rows, 8)
    depth = data.get("depth") or {}
    if market == "BTC":
        asks = list(depth.get("btc_ask_ladder") or [])
        bids = list(depth.get("btc_bid_ladder") or [])
    else:
        asks = list(depth.get("ask_ladder") or [])
        bids = list(depth.get("bid_ladder") or [])
    asks = [(float(r[0]), float(r[1])) for r in asks]
    bids = [(float(r[0]), float(r[1])) for r in bids]
    if not asks and not bids:
        return ["[#738794]waiting for book…[/]"]
    largest = max([s for _, s in asks] + [s for _, s in bids], default=0.0)
    bar_width = 6

    # Summary item(s) at the top of each book-depth panel.
    summary: list[str] = []
    if market == "BTC":
        imb_pct = float(depth.get("btc_imbalance_pct") or 0.0)
        imb_col = "#5aa9ff" if imb_pct >= 0 else "#ef6b6b"
        bias = str(depth.get("btc_bias_side") or "").strip().upper()
        lead_txt = (f"[#738794] lead[/] {bias}" if bias
                    else "[#738794] neutral[/]")
        summary.append(
            f"[#738794]IMB[/] [{imb_col}]{imb_pct:+.0f}%[/]{lead_txt}")
        btc_bid = float(depth.get("btc_bid_usd") or 0.0)
        btc_ask = float(depth.get("btc_ask_usd") or 0.0)
        if btc_bid > 0 or btc_ask > 0:
            summary.append(
                f"[#738794]BOOK[/] [#5aa9ff]B ${btc_bid/1e6:.1f}M[/]  "
                f"[#ef6b6b]A ${btc_ask/1e6:.1f}M[/]")
    else:
        imb_pct = float(depth.get("imbalance") or 0.0) * 100.0
        imb_col = "#5aa9ff" if imb_pct >= 0 else "#ef6b6b"
        sg = depth.get("short_guard") or {}
        guard_ok = bool(sg.get("ok", True)) if sg else True
        guard_col = "#5aa9ff" if guard_ok else "#ef6b6b"
        guard_txt = "SHORT OK" if guard_ok else "SHORT BLOCK"
        summary.append(
            f"[#738794]IMB[/] [{imb_col}]{imb_pct:+.0f}%[/] "
            f"[{guard_col}]{guard_txt}[/]")
        vacuum = str(depth.get("vacuum_side") or "").strip().upper()
        thin = str(depth.get("thin_side") or "").strip().upper()
        if vacuum:
            struct_txt, struct_col = f"VACUUM {vacuum}", "#ef6b6b"
        elif thin:
            struct_txt, struct_col = f"THIN {thin}", "#ef6b6b"
        else:
            struct_txt, struct_col = "DEPTH OK", "#5aa9ff"
        summary.append(
            f"[#738794]BOOK[/] [{struct_col}]{struct_txt}[/]")
        pc = data.get("phase_confirmation") or {}
        atr_state = str(pc.get("atr_state") or "NO_DATA").strip().upper()
        if atr_state != "NO_DATA":
            atr_dir = str(pc.get("atr_direction") or "neutral").strip().lower()
            atr_spiked = bool(pc.get("atr_spike", False))
            try:
                atr_mag = float(pc.get("atr_magnitude") or 0.0)
            except (TypeError, ValueError):
                atr_mag = 0.0
            if atr_spiked and atr_dir == "long":
                spike_txt = f"[#58d68d]\u25b2 UP {atr_mag:.2f}x[/]"
            elif atr_spiked and atr_dir == "short":
                spike_txt = f"[#ef6b6b]\u25bc DOWN {atr_mag:.2f}x[/]"
            else:
                spike_txt = f"[white]\u2500 {atr_mag:.2f}x[/]"
            summary.append(f"[#738794]SPIKE[/] {spike_txt}")

    half = min(BOOK_DEPTH_LEVELS, max(1, (rows - 2 - len(summary)) // 2))

    def fmt(price: float, size: float, color: str) -> str:
        filled = (max(1, int(round(size / largest * bar_width)))
                  if largest > 0 else 0)
        bar = "█" * filled + "·" * max(0, bar_width - filled)
        label = f"{size/1000:.1f}k" if size >= 1000 else f"{size:.0f}"
        return f"[{color}]{price:>7.0f} {bar} {label:<5}[/]"

    # Asks: nearest `half` levels, highest at top down to best ask (nearest
    # spread) at bottom. Bids: nearest `half` levels, highest first.
    asks_sorted = sorted(asks, key=lambda x: x[0])[:half][::-1]
    bids_sorted = sorted(bids, key=lambda x: x[0], reverse=True)[:half]
    lines = list(summary)
    lines.append("[#ef6b6b bold]── ASK ──[/]")
    lines += [fmt(p, sz, "#ef6b6b") for p, sz in asks_sorted]
    lines.append("[#5aa9ff bold]── BID ──[/]")
    lines += [fmt(p, sz, "#5aa9ff") for p, sz in bids_sorted]
    return lines


SLOT_COLUMNS = (
    ("SLOT", 8, "left"), ("LEV G/V/P/E", 20, "right"), ("CHUNKS", 8, "right"),
    ("RANGE", 20, "right"), ("PAIR", 22, "left"),
    ("CLASS", 9, "left"), ("BUDGET", 9, "right"),
    ("PNL", 16, "right"),
    ("STRATEGY", 18, "left"), ("SIG", 9, "center"), ("SIZE", 8, "right"),
    ("NOTIONAL", 10, "right"),
    ("ENTRY", 11, "right"),
    ("STATE", 8, "center"), ("R", 7, "right"), ("SL", 11, "right"),
    ("TP1", 11, "right"), ("TP2", 11, "right"), ("AGE", 6, "right"),
    ("BE", 4, "center"),
)

COMPACT_SLOT_KEYS = ("SLOT", "LEV G/V/P/E", "CHUNKS", "RANGE", "PNL",
                     "STRATEGY", "STATE")

STRATEGY_COLUMNS = (
    ("ON", 3, "center"), ("KEY", 20, "left"), ("TIER", 4, "center"),
    ("TF", 4, "center"), ("NAME", 25, "left"), ("WR", 7, "right"),
    ("DD", 7, "right"), ("FREQ", 6, "right"), ("GOV", 8, "center"),
    ("R", 10, "center"),
    ("PROX", 10, "right"), ("STATE", 9, "center"), ("WEIGHT", 6, "right"),
    ("LIVE", 6, "right"), ("LIVE PNL", 12, "right"), ("STATUS", 56, "left"),
)

# The Vultr console is commonly an 80-column tmux pane. At that width only the
# decision fields fit without horizontal scrolling; full details remain
# available through the wider layout and the Events tab.
COMPACT_STRATEGY_KEYS = ("ON", "KEY", "TF", "WR", "R", "PROX")
MAX_STRATEGY_DESK_ROWS = 15
STRATEGY_DESK_CHROME = 3  # panel border/title + DataTable header
COMPACT_STRATEGY_COLUMNS = (
    ("ON", 4, "center"), ("KEY", 16, "left"), ("TF", 4, "center"),
    ("WR", 7, "right"), ("DD", 5, "right"), ("FREQ", 5, "right"),
    ("GOV", 6, "center"),
    ("R", 8, "center"), ("PROX", 7, "right"), ("STATE", 12, "center"),
)
COMPACT_SLOT_COLUMNS = (
    ("SLOT", 7, "left"), ("LEV G/V/P/E", 20, "right"),
    ("CHUNKS", 7, "right"), ("RANGE", 17, "right"), ("PNL", 11, "right"),
    ("STRATEGY", 8, "left"), ("STATE", 5, "center"),
)

# Numeric strategy columns read best highest-first; text columns read A-Z.
STRATEGY_SORT_DESC_FIRST = {"WR", "DD", "FREQ", "GOV", "R", "PROX", "WEIGHT",
                            "LIVE", "LIVE PNL"}


def _number(value: Any, default: float = 0.0) -> float:
    """Coerce snapshot values for numeric sorting without crashing the board."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number == number else default


def _proximity_value(row: dict[str, Any]) -> float | None:
    """Return a real proximity reading; None means the strategy has none."""
    value = row.get("proximity_pct")
    if value is None or value == "":
        return None
    number = _number(value, float("nan"))
    # The engine uses -100.0 as its "not calibrated" sentinel.
    if number != number or number <= -100.0:
        return None
    return number


def _is_signal_block_reason(reason: Any) -> bool:
    """True only for traffic-red, operator, or operational blockers.

    Funnel and strategy-trigger failures are timing waits, and legacy technical
    labels (volume, RSI, desirability, S/R, direction) must never render as
    permission blocks after traffic has allowed the entry.
    """
    text = _plain(reason).upper()
    if not text or text in ("WAITING", "READY", "OPEN"):
        return False
    if text.startswith("WAIT") or "FUNNEL" in text or "TRIGGER" in text:
        return False
    markers = (
        "TRAFFIC RED", "BLOCK TRAFFIC", "SAFETY", "HALT", "KILL",
        "OPERATOR", "SETUP", "STALE", "ERROR", "REJECT", "MARGIN",
        "SPREAD", "DISABLED", "NOT READY",
    )
    return any(marker in text for marker in markers)


def _timeframe_minutes(value: Any) -> float:
    """Convert a timeframe label like ``15m``/``1h`` into minutes for sorting."""
    text = _plain(value).lower()
    unit = text[-1:] if text else ""
    try:
        amount = float(text[:-1])
    except ValueError:
        return 1e9
    factor = {"m": 1.0, "h": 60.0, "d": 1440.0}.get(unit)
    return 1e9 if factor is None else amount * factor


def _strategy_status(row: dict[str, Any]) -> str:
    """Describe the live signal state, gate reason, and Governor context."""
    reject = _plain(row.get("margin_reject"))
    if reject:
        return f"REJECT {reject}"
    if not row.get("enabled"):
        return "OFF"
    state = _strategy_state(row)
    side = _plain(row.get("signal_side")).upper()
    entry = _plain(row.get("signal_entry_type")).upper()
    reason = _plain(row.get("signal_reason")).upper() or "WAITING"
    sr_level = _plain(row.get("signal_sr_level"))
    proximity = _proximity_value(row)
    if state == "PAUSED":
        head = "PAUSED"
    elif row.get("in_position"):
        head = f"OPEN {side or '—'} {entry or '—'}"
    elif state == "TRIGGERED" or row.get("signal_available"):
        head = f"READY {side or '—'} {entry or '—'}"
    elif reason.startswith("WAIT"):
        head = " ".join(part for part in (reason, side, entry) if part)
    elif _is_signal_block_reason(reason):
        clean_reason = (reason[6:].strip()
                        if reason.startswith("BLOCK ") else reason)
        head = f"BLOCK {clean_reason}"
    elif reason not in ("WAITING", "READY", "OPEN"):
        head = " ".join(part for part in (f"WAIT {reason}", side, entry) if part)
    elif proximity is not None:
        head = f"WAIT {proximity:+.0f}% {side or '—'} {entry or '—'}"
    else:
        head = f"WAIT {side or '—'} {entry or '—'}"
    parts = [head]
    if sr_level and state != "OFF":
        parts.append(f"S/R {sr_level}")
    if proximity is not None and "%" not in head:
        parts.append(f"{proximity:+.0f}%")
    phase = _plain(row.get("signal_phase"))
    if phase and state != "OFF":
        parts.append(f"PH {phase}")
    if reason not in ("WAITING", "READY", "OPEN") and reason not in head:
        parts.append(reason)
    conviction = _plain(row.get("conviction"))
    if conviction and row.get("in_position"):
        parts.append(f"C {conviction}")
    gov = row.get("governor") or {}
    if gov and str(gov.get("source") or "") != "EMPTY":
        gov_text = (f"G L{int(_number(gov.get('level'), 0))}"
                    f"/F{int(_number(gov.get('indicator_level'), 0))}")
        if int(_number(gov.get("trades"), 0)):
            gov_text += f" n{int(_number(gov.get('trades'), 0))}"
        gov_text += f" WR{_number(gov.get('wr')):.0f}%"
        if _number(gov.get("leverage"), 0) > 0:
            gov_text += f" {_number(gov.get('leverage')):.1f}x"
        parts.append(gov_text)
    triggered_at = float(row.get("triggered_at") or 0.0)
    if triggered_at > 0 and state == "TRIGGERED":
        parts.append(f"TRIG {_duration_short(max(0.0, time.time() - triggered_at))} ago")
    reentry = float(row.get("reentry_remaining_secs") or 0.0)
    if reentry > 0:
        parts.append(f"CD {_duration_short(reentry)}")
    live_closed = int(_number(row.get("live_closed_trades"), 0))
    if live_closed > 0:
        live_wins = int(_number(row.get("live_win_trades"), 0))
        parts.append(f"LIVE {live_wins}/{live_closed}")
    if row.get("in_position") and _number(row.get("time_stop_min"), 0) > 0:
        parts.append(f"TS {_duration_short(_number(row.get('time_stop_min')) * 60)}")
    if row.get("reduced"):
        parts.append("REDUCED")
    return " · ".join(parts)


def _duration_short(seconds: Any) -> str:
    """Compact duration label for cooldowns, ages, and time stops."""
    value = max(0, int(_number(seconds, 0)))
    if value >= 3600:
        return f"{value // 3600}h{(value % 3600) // 60:02d}"
    if value >= 60:
        return f"{value // 60}m"
    return f"{value}s"


def _governor_detail(gov: dict[str, Any]) -> str:
    """Full Governor context for the strategy-info modal."""
    if not gov or str(gov.get("source") or "") == "EMPTY":
        return "none"
    parts = [
        f"cell {_plain(gov.get('cell')) or '—'}",
        f"source {_plain(gov.get('source')) or '—'}",
        f"level L{int(_number(gov.get('level'), 0))}/F{int(_number(gov.get('indicator_level'), 0))}",
        f"lev {_number(gov.get('leverage')):.2f}x",
        f"sample {int(_number(gov.get('trades'), 0))}",
        f"WR {_number(gov.get('wr')):.1f}%",
        f"ATR {_number(gov.get('avg_atr')):.4f}",
        f"RSI {_number(gov.get('avg_rsi')):.1f}",
        f"ST {_number(gov.get('avg_st')):+.2f}",
        f"VOL {_number(gov.get('avg_vol')):.2f}",
    ]
    filters = [str(item) for item in (gov.get("filters") or []) if str(item)]
    if filters:
        parts.append(f"filters {', '.join(filters)}")
    return " · ".join(parts)


def _strategy_detail_lines(row: dict[str, Any]) -> list[str]:
    """Readable multi-line status block for the strategy-info modal."""
    key = _plain(row.get("key")) or "?"
    name = _plain(row.get("name")) or "—"
    side = _plain(row.get("signal_side")).upper() or "—"
    entry = _plain(row.get("signal_entry_type")).upper() or "—"
    reason = _plain(row.get("signal_reason")).upper() or "WAITING"
    sr_level = _plain(row.get("signal_sr_level")) or "—"
    phase = _plain(row.get("signal_phase")).upper() or "—"
    proximity = _proximity_value(row)
    prox_text = "—" if proximity is None else f"{proximity:+.1f}%"
    live_closed = int(_number(row.get("live_closed_trades"), 0))
    live_wins = int(_number(row.get("live_win_trades"), 0))
    live_wr = (live_wins / live_closed * 100.0) if live_closed else 0.0
    return [
        f"{key} · {name}",
        f"STATUS     {_strategy_status(row)}",
        f"SIGNAL     {side} {entry} · reason {reason} · available {bool(row.get('signal_available'))} · trigger {bool(row.get('signal_trigger'))}",
        f"LOCATION   S/R {sr_level} · proximity {prox_text} · phase {phase} · TF {_plain(row.get('timeframe')) or '—'} · tier T{row.get('tier', '?')}",
        f"GOVERNOR   {_governor_detail(row.get('governor') or {})}",
        f"PERFORMANCE WR {_number(row.get('win_rate')):.1f}% · DD {_number(row.get('max_dd')):.2f}% · freq {row.get('annual_trades', '—')} · R {_number(row.get('tp1_r')):.1f}/{_number(row.get('tp2_r')):.1f} · weight {row.get('weight', '—')}",
        f"LIVE       closed {live_closed} · wins {live_wins} · WR {live_wr:.1f}% · realized {_money(row.get('live_realized_pnl'), True)}",
        f"CONTROL    enabled {bool(row.get('enabled'))} · paused {bool(row.get('paused'))} · in-position {bool(row.get('in_position'))} · reduced {bool(row.get('reduced'))} · conviction {_plain(row.get('conviction')) or '—'}",
        f"TIMING     trigger age {_duration_short(max(0.0, time.time() - float(row.get('triggered_at') or 0.0))) if float(row.get('triggered_at') or 0.0) > 0 else '—'} · reentry {_duration_short(row.get('reentry_remaining_secs'))} · time-stop {_duration_short(_number(row.get('time_stop_min')) * 60)}",
        f"EXIT       last {_plain(row.get('last_exit_reason')) or '—'} · reject {_plain(row.get('margin_reject')) or 'none'}",
    ]


def _strategy_state_compact(row: dict[str, Any]) -> str:
    """Narrow signal state for the compact Strategy Desk."""
    state = _strategy_state(row)
    if state == "OFF":
        return "OFF"
    side_raw = _plain(row.get("signal_side")).lower()
    side = "S" if side_raw.startswith("s") else "L" if side_raw.startswith("l") else "—"
    entry = (_plain(row.get("signal_entry_type")).upper() or "—")[:2]
    reason = _plain(row.get("signal_reason")).upper()
    if state == "PAUSED":
        return "PAUSED"
    if state == "OPEN":
        return f"OPEN {side}"
    if state == "TRIGGERED" or row.get("signal_available"):
        return f"RDY {side}/{entry}"
    if reason in ("TRAFFIC RED", "BLOCK TRAFFIC RED"):
        return "BLK TRAFFIC"
    if reason.startswith("WAIT"):
        if "FUNNEL" in reason:
            return "WAIT FUNNEL"
        if "TRIGGER" in reason:
            return "WAIT TRIG"
        if "SCALE" in reason:
            return "WAIT SCALE"
        return f"WAIT {side}" if side != "—" else "WAIT"
    if _is_signal_block_reason(reason):
        if reason.endswith(" BLOCK"):
            reason = reason[:-6]
        reason = {
            "SAFETY HALT": "HALT",
            "SETUP NOT READY": "SETUP",
        }.get(reason, reason)
        return f"BLK {reason[:10]}"
    if reason not in ("", "WAITING", "READY", "OPEN"):
        return "WAIT TIMING"
    proximity = _proximity_value(row)
    if proximity is None:
        return f"WAIT {side}"
    return f"{state[:4]} {proximity:+.0f}%"


def _signal_summary_line(data: dict[str, Any]) -> str:
    """One-line summary of ready signals versus raw triggers."""
    availability = data.get("signal_availability") or {}
    ready = list(availability.get("ready") or [])
    raw = list(availability.get("raw_trigger_keys") or [])
    phase = _plain(availability.get("phase")) or "—"
    if ready:
        top = ready[0]
        side = _plain(top.get("side")).upper() or "—"
        entry = _plain(top.get("entry_type")).upper() or "—"
        proximity = _number(top.get("proximity_pct"), -100.0)
        return (f"[#738794]SIGNAL[/] [{STATUS_BLUE}]READY {len(ready)}[/] "
                f"{_plain(top.get('key'))} {side} {entry} "
                f"{proximity:+.1f}% [#738794]raw[/] {len(raw)} "
                f"[#738794]phase[/] {phase}")
    return (f"[#738794]SIGNAL[/] [{STATUS_WHITE}]WAIT[/] ready 0 "
            f"[#738794]raw[/] {len(raw)} [#738794]phase[/] {phase}")


def _governor_value(row: dict[str, Any]) -> str:
    """Pooled signal-type tier, e.g. ``L2/F5`` (leverage / filter level)."""
    gov = row.get("governor") or {}
    if not gov or str(gov.get("source") or "") == "EMPTY":
        return "—"
    level = int(_number(gov.get("level"), 0))
    indicator = int(_number(gov.get("indicator_level"), 0))
    return f"L{level}/F{indicator}"


# Pooled Governor cells: every strategy and timeframe feeds one of these ten
# signal-type buckets (2 sides x 5 S/R entry types). Timeframe only picks the
# ATR floor / trigger timing and phase is recorded as context, so neither is
# part of the key. Evidence from one strategy teaches every other strategy.
GOV_SIDES = ("LONG", "SHORT")
GOV_ENTRY_TYPES = ("BOUNCE", "BREAKOUT", "RETEST", "FAKEOUT", "SWEEP")
GOV_CELL_ORDER = tuple(f"{side}|{entry}" for side in GOV_SIDES
                       for entry in GOV_ENTRY_TYPES)


def _gov_cell_map(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Index the pooled ``cells_detail`` rows by their ``SIDE|ENTRY`` key."""
    gov = data.get("governor") or {}
    return {str(row.get("cell") or "").upper(): row
            for row in (gov.get("cells_detail") or [])
            if row.get("cell")}


def _gov_wr_color(wr: float, trades: int) -> str:
    """Three-color read: blue = healthy cell, white = neutral, red = adverse."""
    if trades <= 0:
        return STATUS_WHITE
    if wr >= 55.0:
        return STATUS_BLUE
    if wr >= 50.0:
        return STATUS_WHITE
    return STATUS_RED


def _phase_context(data: dict[str, Any]) -> tuple[str, str]:
    """Phase recorded with a trigger right now: BEAR / CONSOLIDATION / BULL.

    The Governor pools cells across phases; the phase is captured per trade as
    context. The live snapshot exposes the same regime through the ticker and
    directional vote, so derive the label without inventing engine state.
    """
    ticker = data.get("ticker") or {}
    kind = str(ticker.get("kind") or "").lower()
    state = str((data.get("directional") or {}).get("state") or "neutral").lower()
    market_state = int(_number(data.get("market_state"), 0))
    if kind == "consolidation" or market_state == 2:
        return "CONSOLIDATION", STATUS_WHITE
    if state == "long":
        return "BULL", STATUS_BLUE
    if state == "short":
        return "BEAR", STATUS_BLUE
    return "CONSOLIDATION", STATUS_WHITE


def _main_macro_panel_phase(data: dict[str, Any]) -> tuple[str, str, str]:
    """Return the macro-owned MAIN phase shown by the Phase panel."""
    payload = data if isinstance(data, dict) else {}
    confirm = payload.get("phase_confirmation") or {}
    sm = payload.get("sub_market") or {}
    phase = str(confirm.get("raw_phase") or sm.get("main_phase") or "").strip().upper()
    if phase == "WEAKBEAR":
        phase = "WEAK BEAR"
    if phase not in ("BEAR", "WEAK BEAR", "CONSOLIDATION", "BULL", "NEUTRAL"):
        phase, _ = _phase_context(payload)
    color = {
        "BEAR": STATUS_BLUE,
        "WEAK BEAR": STATUS_ORANGE,
        "CONSOLIDATION": STATUS_WHITE,
        "BULL": STATUS_BLUE,
    }.get(phase, STATUS_WHITE)
    detail = {
        "BEAR": "Macro bear confirmed; GREEN controls scale-in.",
        "WEAK BEAR": "Macro weak-bear transition; KDJ confirms the 3 -> 2 move.",
        "CONSOLIDATION": "Macro range/consolidation; traffic light stays RED.",
        "BULL": "Macro bullish; SHORT entries are blocked and the light is RED.",
        "NEUTRAL": "Macro has no directional edge; traffic light stays RED.",
    }.get(phase, "Macro phase unavailable.")
    return phase, color, detail


def _gov_evidence_level(row: dict[str, Any] | None,
                        levels: dict[str, Any], tol: float) -> int:
    """Highest Governor tier the cell's samples + WR satisfy (L1..L5)."""
    trades = int(_number((row or {}).get("trades"), 0))
    wr = _number((row or {}).get("wr"))
    best = 0
    for lev in range(1, 6):
        req = levels.get(str(lev)) or {}
        req_trades = int(_number(req.get("trades"), 0))
        if req_trades <= 0:
            continue
        if trades >= req_trades and wr >= _number(req.get("wr")) - tol:
            best = lev
    return best


def _gov_side_segment(row: dict[str, Any] | None, levels: dict[str, Any],
                      tol: float) -> str:
    """One side of a pooled cell: ``LV n WR R ATR RSI ST VOL``."""
    row = row or {}
    trades = int(_number(row.get("trades"), 0))
    if trades <= 0:
        return "[#738794]L —  n —  WR —%  R —   ATR —  RSI —  ST —  V —[/]"
    wr = _number(row.get("wr"))
    avg_r = _number(row.get("avg_r"))
    atr = _number(row.get("avg_atr"))
    rsi = _number(row.get("avg_rsi"))
    st = _number(row.get("avg_st"))
    vol = _number(row.get("avg_vol"))
    level = _gov_evidence_level(row, levels, tol)
    lv_col = STATUS_BLUE if level >= 3 else STATUS_WHITE if level else STATUS_RED
    wr_col = _gov_wr_color(wr, trades)
    r_col = STATUS_BLUE if avg_r >= 0 else STATUS_RED
    st_col = STATUS_BLUE if st >= 0 else STATUS_RED
    return (f"[{lv_col}]L{level}[/] "
            f"{trades:>3} [{wr_col}]{wr:>3.0f}%[/] "
            f"[{r_col}]{avg_r:+.2f}[/] {atr:.3f} {rsi:>3.0f} "
            f"[{st_col}]{st:+.0f}[/] {vol:.1f}k")


def _gov_entry_header() -> str:
    """Column legend for the compact two-side pooled-cell rows."""
    seg = ("[#738794]L  n   WR   R   ATR  RSI  ST   V[/]")
    return f"[#738794]{'ENTRY':<9}[/] {seg}   ┃   {seg}"


def _gov_entry_row(entry: str, by_cell: dict[str, dict[str, Any]],
                   levels: dict[str, Any], tol: float) -> str:
    """One entry type with LONG on the left and SHORT on the right."""
    long_row = by_cell.get(f"LONG|{entry}")
    short_row = by_cell.get(f"SHORT|{entry}")
    return (f"[#8fd7ff]{entry:<9}[/]"
            f"  {_gov_side_segment(long_row, levels, tol)}"
            f"   ┃   {_gov_side_segment(short_row, levels, tol)}")


def _gov_dashboard_lines(data: dict[str, Any]) -> list[str]:
    """Expanded Governor cell view: one row per entry type, LONG | SHORT.

    Each row shows evidence level, trade count, win rate, avg R, ATR, RSI,
    Supertrend and volume for both sides of the same S/R entry type.
    """
    gov = data.get("governor") or {}
    by_cell = _gov_cell_map(data)
    filled = sum(1 for cell in GOV_CELL_ORDER if by_cell.get(cell))
    levels = gov.get("levels") or {}
    l1 = levels.get("1") or {}
    phase, phase_col = _phase_context(data)
    detail = list(gov.get("cells_detail") or [])
    top = detail[0] if detail else None
    tol = _number(gov.get("tol"), 0.0)

    lines = [
        f"[#738794]POOL[/] side|entry · all TF  "
        f"cells [{STATUS_BLUE if filled else STATUS_WHITE}]{filled}/10[/]"
        f"[#738794]  phase[/] [{phase_col}]{phase}[/]"
        f"[#738794]  L1[/] {int(_number(l1.get('trades'), 0))}"
        f"@{_number(l1.get('wr')):.0f}%"
        f"[#738794]  tol[/] ±{tol:.1f}",
        _gov_entry_header(),
        "",
    ]
    for entry in GOV_ENTRY_TYPES:
        lines.append(_gov_entry_row(entry, by_cell, levels, tol))
    lines.append("")
    if top:
        lines.append(
            f"[#738794]top[/] [#8fd7ff]{_plain(top.get('cell'))}[/] "
            f"[#738794]L{_gov_evidence_level(top, levels, tol)}[/] "
            f"n={int(_number(top.get('trades'), 0))} "
            f"WR={_number(top.get('wr')):.0f}% "
            f"R={_number(top.get('avg_r')):+.2f}")
        lines.append(
            f"[#738794]   ATR[/] {_number(top.get('avg_atr')):.3f} "
            f"[#738794]RSI[/] {_number(top.get('avg_rsi')):.0f} "
            f"[#738794]ST[/] {_number(top.get('avg_st')):+.0f} "
            f"[#738794]V[/] {_number(top.get('avg_vol')):.1f}")
    else:
        lines.append(
            "[#738794]warming up — shadow trades build the pooled cells[/]")
    return lines


def _strategy_state(row: dict[str, Any]) -> str:
    """Return the Strategy Desk state without making every approach look armed."""
    proximity = _proximity_value(row)
    if proximity is None:
        proximity = -100.0
    triggered_at = float(row.get("triggered_at") or 0.0)
    if row.get("in_position"):
        return "OPEN"
    if row.get("paused"):
        return "PAUSED"
    if row.get("enabled"):
        age = time.time() - triggered_at
        if triggered_at > 0 and 0 <= age <= STRATEGY_TRIGGER_TTL_SECS:
            return "TRIGGERED"
        if proximity >= 50.0:
            return "ARMED"
        if proximity >= 10.0:
            return "NEAR"
        return "IDLE"
    return "OFF"


def _strategy_values(row: dict[str, Any], compact: bool = False) -> dict[str, str]:
    """Build display values shared by initial rows and in-place updates."""
    proximity = _proximity_value(row)
    freq = row.get("annual_trades")
    return {
        "ON": "ON" if row.get("enabled") else "OFF",
        "KEY": _plain(row.get("key")),
        "TIER": f"T{row.get('tier', '?')}",
        "TF": _plain(row.get("timeframe")),
        "NAME": _plain(row.get("name")),
        "WR": f"{float(row.get('win_rate') or 0):.1f}%",
        "DD": f"{float(row.get('max_dd') or 0):.2f}%",
        "FREQ": "n/a" if freq is None else str(freq),
        "GOV": _governor_value(row),
        "R": f"{float(row.get('tp1_r') or 0):.1f}/{float(row.get('tp2_r') or 0):.1f}",
        "PROX": "—" if proximity is None else f"{proximity:+.1f}%",
        "STATE": (_strategy_state_compact(row) if compact
                  else _strategy_state(row)),
        "WEIGHT": str(row.get("weight", "")),
        "LIVE": str(row.get("live_closed_trades", 0)),
        "LIVE PNL": _money(row.get("live_realized_pnl"), True),
        "STATUS": _strategy_status(row),
    }


STRATEGY_TRIGGER_TTL_SECS = max(
    0.0, float(os.getenv("STRATEGY_TRIGGER_TTL_SECS", "120")))
STRATEGY_STATE_ORDER = {
    "OPEN": 0, "PAUSED": 1, "TRIGGERED": 2, "ARMED": 3, "NEAR": 4,
    "IDLE": 5, "OFF": 6,
}


def _capture_table_view(table: DataTable) -> dict[str, Any] | None:
    """Remember scroll/cursor before a snapshot rerender clears the table."""
    try:
        row_key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
    except Exception:
        row_key = None
    try:
        return {
            "row_key": row_key,
            "row": int(table.cursor_coordinate.row),
            "column": int(table.cursor_coordinate.column),
            "x": float(table.scroll_x),
            "y": float(table.scroll_y),
        }
    except Exception:
        return None


def _restore_table_view(table: DataTable, view: dict[str, Any] | None) -> None:
    """Restore a table view after new rows have been laid out."""
    if not view:
        return

    def restore() -> None:
        try:
            row = int(view["row"])
            row_key = view.get("row_key")
            if row_key is not None and row_key in table.rows:
                row = table.get_row_index(row_key)
            row = min(max(0, row), max(0, table.row_count - 1))
            column = min(max(0, int(view["column"])),
                         max(0, len(table.columns) - 1))
            table.move_cursor(row=row, column=column, scroll=False)
            # Never fight an operator who is actively scrolling. Snapshots
            # refresh once per second, so only restore an idle table.
            grabbed = (getattr(table, "is_vertical_scrollbar_grabbed", False)
                       or getattr(table, "is_horizontal_scrollbar_grabbed", False))
            if not grabbed and not table.is_scrolling:
                table.scroll_to(x=view["x"], y=view["y"], animate=False,
                                force=True)
        except Exception:
            pass

    table.call_after_refresh(restore)


class SlotTable(DataTable):
    """Slot ledger table; the consolidated view supports double-click close."""

    def on_click(self, event: events.Click) -> None:
        if self.app._resolved_layout() == "compact":
            self.app._read_only_notice()
            return
        if event.button != 1 or event.chain < 2:
            return
        meta = event.style.meta
        row_index = meta.get("row")
        if (row_index is None or row_index < 0
                or meta.get("out_of_bounds", False)):
            return
        try:
            cell_key = self.coordinate_to_cell_key(
                Coordinate(row_index, max(0, event.style.meta.get("column", 0))))
            row_key = str(getattr(cell_key.row_key, "value", ""))
        except Exception:
            row_key = ""
        if not row_key:
            # Textual can report the border row for the last visible row.
            # Fall back to the rendered cursor row so SLOT-08 remains clickable.
            try:
                cell_key = self.coordinate_to_cell_key(self.cursor_coordinate)
                row_key = str(getattr(cell_key.row_key, "value", ""))
            except Exception:
                return
        elif row_index >= self.row_count:
            # A click on the bottom border can report the row just past the
            # table (notably SLOT-08). Treat it as the final visible row.
            row_index = max(0, self.row_count - 1)
            try:
                cell_key = self.coordinate_to_cell_key(Coordinate(row_index, 0))
                row_key = str(getattr(cell_key.row_key, "value", ""))
            except Exception:
                return
        self.cursor_coordinate = Coordinate(row_index, 0)
        self.app._close_slot_row(row_key)
        event.stop()


class StrategyTable(DataTable):
    """Strategy table; only the consolidated view supports ON/OFF toggling.

    Textual only emits ``CellSelected`` when the clicked cell is already the
    active cursor cell. With a row cursor the ON column never emits it, so the
    board looked unresponsive until a second click. Resolve the click target
    directly and let the app toggle the strategy on every ON-cell press.
    """

    def on_click(self, event: events.Click) -> None:
        """Toggle ON cells before DataTable's internal click handler runs."""
        if self.app._resolved_layout() == "compact":
            # Cell view is read-only for trade actions; header clicks still
            # fall through so display sorting keeps working without a toast.
            meta = event.style.meta
            row_index = meta.get("row")
            if event.button == 1 and row_index is not None and row_index >= 0:
                self.app._read_only_notice()
            return
        meta = event.style.meta
        row_index = meta.get("row")
        column_index = meta.get("column")
        if (event.button == 1 and row_index is not None and row_index >= 0
                and column_index is not None
                and column_index >= 0
                and not meta.get("out_of_bounds", False)):
            try:
                cell_key = self.coordinate_to_cell_key(
                    Coordinate(row_index, column_index))
                column_key = str(getattr(cell_key.column_key, "value", ""))
                row_key = str(getattr(cell_key.row_key, "value", ""))
            except Exception:
                column_key = row_key = ""
            if column_key == "ON" and row_key:
                self.cursor_coordinate = Coordinate(row_index, column_index)
                self.app.run_worker(
                    self.app._toggle_strategy(row_key), exclusive=True)
                event.stop()


class ModeScreen(ModalScreen[dict[str, Any] | None]):
    """Confirm a Live/Dry switch and collect credentials when needed."""

    CSS = """
    ModeScreen { align: center middle; background: #0b0f14 70%; }
    #mode-dialog {
        width: 72; height: auto; max-height: 22;
        padding: 1 2; border: thick #2b6f92; background: #0e151c;
    }
    #mode-title { color: #8fd7ff; text-style: bold; }
    #mode-copy { color: #d6e2ea; height: auto; }
    #mode-dialog Input { margin: 1 0 0 0; }
    #allow-existing { margin-top: 1; height: auto; }
    #mode-buttons { height: 3; margin-top: 1; }
    #mode-buttons Button { margin-right: 1; min-width: 10; }
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, current_mode: str, target: str = "") -> None:
        super().__init__()
        self.current_mode = current_mode
        self.target = target

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="mode-dialog"):
            yield Static("RUN MODE", id="mode-title")
            prompt = (f"Confirm switch to {self.target.upper()}. "
                      if self.target else "")
            yield Static(
                f"Current: {self.current_mode}. {prompt}Switching is refused "
                "while a bot-tracked position is open. LIVE normally requires a flat Gate "
                "account; the override allows existing Gate exposure to stay unmanaged.",
                id="mode-copy", markup=False)
            yield Input(placeholder="Gate API key (blank = use saved .env)",
                        id="api-key")
            yield Input(placeholder="Gate API secret (blank = use saved .env)",
                        id="api-secret", password=True)
            yield Checkbox(
                "LIVE override: allow existing Gate exposure (not managed by the bot)",
                id="allow-existing")
            with Horizontal(id="mode-buttons"):
                yield Button("LIVE", id="live", variant="error")
                yield Button("DRY RUN", id="dry")
                yield Button("Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(None)
            return
        if event.button.id == "live":
            key = self.query_one("#api-key", Input).value.strip()
            secret = self.query_one("#api-secret", Input).value.strip()
            if not key and not secret:
                # An empty pair is allowed only when the supervisor already
                # holds credentials; the engine gives the definitive answer.
                pass
        self.dismiss({
            "mode": "live" if event.button.id == "live" else "dry",
            "api_key": self.query_one("#api-key", Input).value.strip(),
            "api_secret": self.query_one("#api-secret", Input).value.strip(),
            "allow_existing_exposure": bool(
                self.query_one("#allow-existing", Checkbox).value),
        })

    def action_cancel(self) -> None:
        self.dismiss(None)


class ClearStatsScreen(ModalScreen[bool]):
    """Require one explicit confirmation before erasing cumulative stats."""

    CSS = """
    ClearStatsScreen { align: center middle; background: #0b0f14 70%; }
    #clear-dialog {
        width: 58; height: auto; max-height: 12;
        padding: 1 2; border: thick #a88235; background: #0e151c;
    }
    #clear-title { color: #e6edf3; text-style: bold; }
    #clear-copy { color: #d6e2ea; height: auto; }
    #clear-buttons { height: 3; margin-top: 1; }
    #clear-buttons Static {
        width: 14; height: 3; margin-right: 1; padding: 0 1;
        content-align: center middle; text-style: bold;
    }
    #confirm-clear { color: #0b0f14; background: #e6edf3; }
    #cancel-clear { color: #d6e2ea; background: #1d3a4d; }
    """

    BINDINGS = [("escape", "cancel", "Cancel"), ("n", "cancel", "No")]

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="clear-dialog"):
            yield Static("CLEAR STATISTICS", id="clear-title")
            yield Static(
                "This resets realized PnL, win rate, daily PnL, and every "
                "strategy's live statistics. Open positions are not changed. "
                "A timestamped backup of the stats file is kept.",
                id="clear-copy", markup=False)
            yield Static(
                "Tip: use CLEAR while flat so the new measurement window "
                "starts from a clean baseline.", markup=False)
            with Horizontal(id="clear-buttons"):
                yield Static(" CLEAR STATS ", id="confirm-clear")
                yield Static(" CANCEL ", id="cancel-clear")

    def on_click(self, event: events.Click) -> None:
        widget_id = str(getattr(event.widget, "id", ""))
        if widget_id not in ("confirm-clear", "cancel-clear"):
            return
        event.stop()
        self.dismiss(widget_id == "confirm-clear")

    def action_cancel(self) -> None:
        self.dismiss(False)


class StrategyInfoScreen(ModalScreen[None]):
    """Full read-only status for one Strategy Desk row."""

    CSS = """
    StrategyInfoScreen { align: center middle; background: #0b0f14 70%; }
    #strategy-info-dialog {
        width: 118; height: auto; max-height: 32;
        padding: 1 2; border: thick #2b6f92; background: #0e151c;
    }
    #strategy-info-title { color: #8fd7ff; text-style: bold; }
    #strategy-info-body { color: #d6e2ea; height: auto; }
    #strategy-info-hint { color: #738794; height: 1; margin-top: 1; }
    """

    BINDINGS = [("escape", "close", "Close"), ("i", "close", "Close")]

    def __init__(self, row: dict[str, Any]) -> None:
        super().__init__()
        self.row = row

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="strategy-info-dialog"):
            yield Static("STRATEGY STATUS", id="strategy-info-title")
            yield Static("\n".join(_strategy_detail_lines(self.row)),
                         id="strategy-info-body", markup=False)
            yield Static("Esc / I close", id="strategy-info-hint")

    def action_close(self) -> None:
        self.dismiss(None)


class GovernorSettingsScreen(ModalScreen[dict[str, Any] | None]):
    """Edit the Governor's per-level win-rate and sample requirements."""

    CSS = """
    GovernorSettingsScreen { align: center middle; background: #0b0f14 70%; }
    #gov-dialog {
        width: 62; height: auto; max-height: 52;
        padding: 1 2; border: thick #2b6f92; background: #0e151c;
    }
    #gov-title { color: #8fd7ff; text-style: bold; }
    #gov-copy { color: #d6e2ea; height: auto; }
    #gov-head { height: 1; color: #738794; }
    .gov-row { height: 3; }
    .gov-row Static { width: 9; content-align: left middle; color: #e6edf3; }
    .gov-row Input { width: 1fr; margin-right: 1; }
    #gov-buttons { height: 3; margin-top: 1; }
    #gov-buttons Button { margin-right: 1; min-width: 12; }
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, config: dict[str, Any], market_options: list[str] | None = None,
                 current_market: str = "",
                 sub_market_config: dict[str, Any] | None = None) -> None:
        super().__init__()
        self.config = config or {}
        self.market_options = sorted(set(str(item) for item in (market_options or [])
                                         if str(item)))
        self.current_market = str(current_market or "")
        self.sub_market_config = dict(sub_market_config or {})

    def _level_value(self, level: int, field: str, default: float) -> str:
        levels = self.config.get("levels") or {}
        payload = levels.get(str(level), levels.get(level, {})) or {}
        return str(payload.get(field, default))

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="gov-dialog"):
            yield Static("GOVERNOR PARAMETERS", id="gov-title")
            yield Static(
                "Each tier is also its leverage cap. A cell must have at "
                "least the sample count and win rate shown here.",
                id="gov-copy", markup=False)
            choices = [(market, market) for market in self.market_options]
            if self.current_market and self.current_market not in self.market_options:
                choices.insert(0, (self.current_market, self.current_market))
            if not choices:
                choices = [("SOL/USDT:USDT", "SOL/USDT:USDT")]
                self.current_market = "SOL/USDT:USDT"
            autonomous = bool(
                self.sub_market_config.get("autonomous_mode", True))
            direction_value = str(
                self.config.get("direction_mode", "short") or "short").lower()
            if direction_value not in ("short", "long", "both"):
                direction_value = "short"
            yield Static("BOT MARKET · shared by every active copier")
            yield Select(choices, value=self.current_market or choices[0][0],
                         allow_blank=False, id="market-select",
                         disabled=autonomous)
            yield Static("MAIN TRADE DIRECTION · SHORT ONLY / LONG ONLY / BOTH")
            yield Select(
                [("Short only", "short"), ("Long only", "long"), ("Both", "both")],
                value=direction_value, allow_blank=False,
                id="direction-mode-select",
                disabled=autonomous)
            yield Static("EXECUTION · SL/TP1 FLOOR · DIRECTIONAL ENTRY GAPS")
            with Horizontal(classes="gov-row"):
                yield Static("SL/TP1 MIN %")
                yield Input(value=str(self.config.get("entry_min_sl_pct", 5.0)),
                            id="entry-min-sl-pct", placeholder="5.0",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("GRID × 4H ATR")
                yield Input(value=str(self.config.get("entry_spacing_atr", 2.0)),
                            id="entry-spacing-atr", placeholder="2.0",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("SAME DIR GAP %")
                yield Input(
                    value=str(self.config.get(
                        "entry_same_direction_gap_pct", 1.5)),
                    id="entry-same-gap-pct", placeholder="1.5",
                    disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("OPPOSITE GAP %")
                yield Input(
                    value=str(self.config.get(
                        "entry_opposite_direction_gap_pct", 1.5)),
                    id="entry-opposite-gap-pct", placeholder="1.5",
                    disabled=autonomous)
            yield Static(
                "MAIN + SUB LADDER ENTRY · CHUNKS · RANGE FROM FIRST ENTRY "
                "(SHORT BELOW/ABOVE; LONG MIRRORS)")
            with Horizontal(classes="gov-row"):
                yield Static("CHUNKS")
                yield Input(
                    value=str(self.config.get("ladder_entry_count", 30)),
                    id="ladder-entry-count", placeholder="30",
                    disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("BELOW %")
                yield Input(
                    value=str(self.config.get("ladder_lower_band_pct", 1.0)),
                    id="ladder-lower-pct", placeholder="1.0",
                    disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("ABOVE %")
                yield Input(
                    value=str(self.config.get("ladder_upper_band_pct", 4.0)),
                    id="ladder-upper-pct", placeholder="4.0",
                    disabled=autonomous)
            yield Static("MAIN SLOT BUDGET & LEVERAGE (master.json · params adjustable)",
                         id="gov-copy-main", markup=False)
            with Horizontal(classes="gov-row"):
                yield Static("MAIN-01 BUDGET % (AUTO · governor sized)")
                yield Input(value=str(self._main_slot_config(1).get("budget_pct", 10.0)),
                            id="main-01-budget-pct", placeholder="10.0",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("MAIN-01 LEVERAGE (AUTO · governor + vol scale)")
                yield Input(value=str(self._main_slot_config(1).get("max_lev", 3.0)),
                            id="main-01-lev", placeholder="3.0",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("MAIN-02 BUDGET % (AUTO · governor sized)")
                yield Input(value=str(self._main_slot_config(2).get("budget_pct", 30.0)),
                            id="main-02-budget-pct", placeholder="30.0",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("MAIN-02 LEVERAGE (AUTO · governor + vol scale)")
                yield Input(value=str(self._main_slot_config(2).get("max_lev", 5.0)),
                            id="main-02-lev", placeholder="5.0",
                            disabled=autonomous)
            yield Static("SUB-MARKET AUTO-SNIPER (LONG/SHORT · de-correlated rotation)",
                         id="gov-copy2", markup=False)
        if autonomous:
            yield Static(
                "AUTONOMOUS MODE (MAIN + SUB) · SL/TP, leverage, risk, ladder "
                "range and chunks are auto-computed from market data (ATR, "
                "governor, volume). Manual param tuning disabled.",
                id="gov-autonomous-banner", markup=False)
        else:
            yield Static(
                "MANUAL MODE · operator-set params are applied.",
                id="gov-manual-banner", markup=False)
            sub_direction_value = str(
                self.sub_market_config.get(
                    "direction_mode", self.sub_market_config.get(
                        "sub_market_direction_mode", "short")) or "short").lower()
            if sub_direction_value == "long_only":
                sub_direction_value = "long"
            elif sub_direction_value == "short_only":
                sub_direction_value = "short"
            elif sub_direction_value == "both_sides":
                sub_direction_value = "both"
            if sub_direction_value not in ("short", "long", "both"):
                sub_direction_value = "short"
            yield Static("SUB TRADE DIRECTION · SHORT ONLY / LONG ONLY / BOTH")
            yield Select(
                [("Short only", "short"), ("Long only", "long"), ("Both", "both")],
                value=sub_direction_value, allow_blank=False,
                id="sub-direction-mode-select",
                disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("AUTO-SNIPE")
                yield Select([("OFF", "0"), ("ON", "1")],
                             value="1" if self.sub_market_config.get("enabled") else "0",
                             id="sub-snipe-enable",
                             disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("EXIT PROBE")
                yield Select([("OFF", "0"), ("ON", "1")],
                             value="1" if self.sub_market_config.get("exit_probe") else "0",
                             id="sub-exit-probe",
                             disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("ENTRY TIMING")
                yield Select([("OFF", "0"), ("ON", "1")],
                             value="1" if str(self.sub_market_config.get(
                                 "entry_timing", True)).strip().lower() not in
                             ("0", "false", "no", "off", "") else "0",
                             id="sub-entry-timing",
                             disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("BOUNCE REJECT")
                yield Select([("OFF", "0"), ("ON", "1")],
                             value="1" if str(self.sub_market_config.get(
                                 "bounce_reject", True)).strip().lower() not in
                             ("0", "false", "no", "off", "") else "0",
                             id="sub-bounce-reject",
                             disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("GOVERNOR SIZING")
                yield Select([("OFF", "0"), ("ON", "1")],
                             value="1" if str(self.sub_market_config.get(
                                 "governor_sizing", True)).strip().lower() not in
                             ("0", "false", "no", "off", "") else "0",
                             id="sub-governor-sizing",
                             disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("VOLATILITY GUARD")
                yield Select([("OFF", "0"), ("ON", "1")],
                             value="1" if str(self.sub_market_config.get(
                                 "volatility_guard", True)).strip().lower() not in
                             ("0", "false", "no", "off", "") else "0",
                             id="sub-volatility-guard",
                             disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("BEAR EXHAUSTION")
                yield Select([("OFF", "0"), ("ON", "1")],
                             value="1" if str(self.sub_market_config.get(
                                 "exhaustion_guard", True)).strip().lower() not in
                             ("0", "false", "no", "off", "") else "0",
                             id="sub-exhaustion-guard",
                             disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("MONTH TRAIN")
                yield Select([("OFF", "0"), ("ON", "1")],
                             value="1" if str(self.sub_market_config.get(
                                 "train_enabled", True)).strip().lower() not in
                             ("0", "false", "no", "off", "") else "0",
                             id="sub-train-enable",
                             disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("TRAIN GATE")
                yield Select([("OFF", "0"), ("ON", "1")],
                             value="1" if str(self.sub_market_config.get(
                                 "train_require", True)).strip().lower() not in
                             ("0", "false", "no", "off", "") else "0",
                             id="sub-train-require",
                             disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("TRAIN DAYS")
                yield Input(value=str(self.sub_market_config.get("train_days", 31)),
                            id="sub-train-days", placeholder="31",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("MAX 1m ATR %")
                yield Input(value=str(self.sub_market_config.get("max_atr_pct", 2.5)),
                            id="sub-max-atr", placeholder="2.5",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("SUB BUDGET % (AUTO · governor sized)")
                yield Input(value=str(self.sub_market_config.get("budget_pct", 60)),
                            id="sub-budget-pct", placeholder="60",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("SUB SLOT MARGIN % (AUTO · governor sized)")
                yield Input(value=str(self.sub_market_config.get("slot_margin_pct", 20)),
                            id="sub-slot-margin-pct", placeholder="20",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("SUB LEVERAGE (AUTO · governor + vol scale)")
                yield Input(value=str(self.sub_market_config.get("leverage", 5)),
                            id="sub-leverage", placeholder="5",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("SUB SL % (AUTO · ATR-based)")
                yield Input(value=str(self.sub_market_config.get("sl_pct", 2.0)),
                            id="sub-sl-pct", placeholder="2.0",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("SUB TP1 % (AUTO · = SL)")
                yield Input(value=str(self.sub_market_config.get("tp_pct", 2.0)),
                            id="sub-tp-pct", placeholder="2.0",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("SUB TP2 % (runner)")
                yield Input(value=str(self.sub_market_config.get("tp2_pct", 10.0)),
                            id="sub-tp2-pct", placeholder="10.0",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("SUB LONG MAX LEV")
                yield Input(value=str(self.sub_market_config.get(
                    "sub_market_long_max_leverage", 2)),
                            id="sub-long-max-lev", placeholder="2",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("EXH SCORE")
                yield Input(value=str(self.sub_market_config.get("exhaustion_score", 60)),
                            id="sub-exhaustion-score", placeholder="60",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("ATR STOP MULT (AUTO · sl_atr_mult)")
                yield Input(value=str(self.sub_market_config.get("atr_sl_mult", 1.5)),
                            id="sub-atr-sl-mult", placeholder="1.5",
                            disabled=autonomous)
            sm_choices = [("auto", "auto")]
            for m in self.market_options:
                if m not in [c[0] for c in sm_choices]:
                    sm_choices.append((m, m))
            sm_current = str(self.sub_market_config.get("main_market", "auto") or "auto")
            if sm_current not in [c[0] for c in sm_choices]:
                sm_choices.append((sm_current, sm_current))
            mode_value = str(self.sub_market_config.get("sub_markets_mode", "auto") or "auto")
            if mode_value not in ("auto", "custom"):
                mode_value = "auto"
            with Horizontal(classes="gov-row"):
                yield Static("MAIN MARKET")
                yield Select(sm_choices, value=sm_current,
                             allow_blank=False, id="sub-main-market",
                             disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("SUB MARKETS MODE")
                yield Select([("AUTO · scan all", "auto"),
                              ("CUSTOM · pick markets", "custom")],
                             value=mode_value, id="sub-markets-mode",
                             disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("SUB MARKETS (comma-separated)")
                yield Input(value=", ".join(self.sub_market_config.get("sub_markets", [])),
                            id="sub-markets-list", placeholder="BTC/USDT:USDT, ETH/USDT:USDT",
                            disabled=autonomous)
            with Horizontal(classes="gov-row"):
                yield Static("MIN SCORE")
                yield Input(value=str(self.sub_market_config.get("min_score", 45)),
                            id="sub-min-score", placeholder="45",
                            disabled=autonomous)
            yield Static("TIER      MIN WR %      MIN TRADES", id="gov-head")
            defaults = {1: 50.0, 2: 55.0, 3: 60.0, 4: 65.0, 5: 70.0}
            for level in range(1, 6):
                with Horizontal(classes="gov-row"):
                    yield Static(f"L{level} · {level}x")
                    yield Input(
                        value=self._level_value(level, "min_wr", defaults[level]),
                        id=f"gov-wr-{level}", placeholder="50.0",
                        disabled=autonomous)
                    yield Input(
                        value=self._level_value(level, "min_trades", 5),
                        id=f"gov-trades-{level}", placeholder="5",
                        disabled=autonomous)
            with Horizontal(id="gov-buttons"):
                yield Button("SAVE", id="gov-save", variant="primary")
                yield Button("Cancel", id="gov-cancel")


    def _main_slot_config(self, slot_no: int) -> dict:
        """Read main slot budget_pct/max_lev from master.json (source of truth)."""
        try:
            import json
            from pathlib import Path
            master_path = Path(__file__).resolve().parent.parent / "strategy_pool" / "master.json"
            data = json.loads(master_path.read_text(encoding="utf-8"))
            slots = data.get("main_slots", {}) if isinstance(data, dict) else {}
            entry = slots.get(f"slot_{slot_no}", {}) if isinstance(slots, dict) else {}
            if isinstance(entry, dict):
                return {"budget_pct": float(entry.get("budget_pct", 10.0 if slot_no == 1 else 30.0)),
                        "max_lev": float(entry.get("max_lev", 3.0 if slot_no == 1 else 5.0))}
        except Exception:
            pass
        return {"budget_pct": 10.0 if slot_no == 1 else 30.0,
                "max_lev": 3.0 if slot_no == 1 else 5.0}

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "gov-cancel":
            self.dismiss(None)
            return
        if event.button.id != "gov-save":
            return
        levels: dict[str, dict[str, Any]] = {}
        try:
            for level in range(1, 6):
                wr = float(self.query_one(f"#gov-wr-{level}", Input).value.strip())
                trades = int(float(
                    self.query_one(f"#gov-trades-{level}", Input).value.strip()))
                if not 0.0 <= wr <= 100.0:
                    raise ValueError(f"L{level} WR must be between 0 and 100")
                if trades < 1:
                    raise ValueError(f"L{level} samples must be at least 1")
                levels[str(level)] = {"min_wr": round(wr, 2),
                                      "min_trades": trades}
            entry_min_sl_pct = float(
                self.query_one("#entry-min-sl-pct", Input).value.strip() or 5.0)
            entry_spacing_atr = float(
                self.query_one("#entry-spacing-atr", Input).value.strip() or 2.0)
            entry_same_gap_pct = float(
                self.query_one("#entry-same-gap-pct", Input).value.strip() or 1.5)
            entry_opposite_gap_pct = float(
                self.query_one("#entry-opposite-gap-pct", Input).value.strip()
                or 1.5)
            ladder_entry_count = int(float(
                self.query_one("#ladder-entry-count", Input).value.strip() or 30))
            ladder_lower_pct = float(
                self.query_one("#ladder-lower-pct", Input).value.strip() or 1.0)
            ladder_upper_pct = float(
                self.query_one("#ladder-upper-pct", Input).value.strip() or 4.0)
            if not 0.1 <= entry_min_sl_pct <= 25.0:
                raise ValueError("SL/TP1 minimum must be between 0.1 and 25%")
            if not 0.0 <= entry_spacing_atr <= 20.0:
                raise ValueError("Grid gap must be between 0 and 20× 4H ATR")
            if not 0.0 <= entry_same_gap_pct <= 50.0:
                raise ValueError("Same-direction gap must be between 0 and 50%")
            if not 0.0 <= entry_opposite_gap_pct <= 50.0:
                raise ValueError("Opposite-direction gap must be between 0 and 50%")
            if not 1 <= ladder_entry_count <= 100:
                raise ValueError("Ladder chunks must be between 1 and 100")
            if not 0.0 <= ladder_lower_pct <= 50.0:
                raise ValueError("Ladder below-entry range must be between 0 and 50%")
            if not 0.0 <= ladder_upper_pct <= 50.0:
                raise ValueError("Ladder above-entry range must be between 0 and 50%")
            direction_mode = str(
                self.query_one("#direction-mode-select", Select).value)
            if direction_mode not in ("short", "long", "both"):
                direction_mode = "short"
        except (TypeError, ValueError) as exc:
            self.notify(str(exc), severity="error")
            return
        sub_config: dict[str, Any] = {}
        try:
            sub_config["enabled"] = str(
                self.query_one("#sub-snipe-enable", Select).value) == "1"
            sub_config["direction_mode"] = str(
                self.query_one("#sub-direction-mode-select", Select).value)
            if sub_config["direction_mode"] not in ("short", "long", "both"):
                sub_config["direction_mode"] = "short"
            sub_config["exit_probe"] = str(
                self.query_one("#sub-exit-probe", Select).value) == "1"
            sub_config["entry_timing"] = str(
                self.query_one("#sub-entry-timing", Select).value) == "1"
            sub_config["bounce_reject"] = str(
                self.query_one("#sub-bounce-reject", Select).value) == "1"
            sub_config["governor_sizing"] = str(
                self.query_one("#sub-governor-sizing", Select).value) == "1"
            sub_config["volatility_guard"] = str(
                self.query_one("#sub-volatility-guard", Select).value) == "1"
            sub_config["exhaustion_guard"] = str(
                self.query_one("#sub-exhaustion-guard", Select).value) == "1"
            sub_config["train_enabled"] = str(
                self.query_one("#sub-train-enable", Select).value) == "1"
            sub_config["train_require"] = str(
                self.query_one("#sub-train-require", Select).value) == "1"
            sub_config["train_days"] = int(float(
                self.query_one("#sub-train-days", Input).value.strip() or 31))
            sub_config["max_atr_pct"] = float(
                self.query_one("#sub-max-atr", Input).value.strip() or 2.5)
            sub_config["budget_pct"] = float(
                self.query_one("#sub-budget-pct", Input).value.strip() or 60)
            sub_config["slot_margin_pct"] = float(
                self.query_one("#sub-slot-margin-pct", Input).value.strip() or 20)
            sub_config["leverage"] = int(float(
                self.query_one("#sub-leverage", Input).value.strip() or 5))
            sub_config["sl_pct"] = float(
                self.query_one("#sub-sl-pct", Input).value.strip() or 2.0)
            sub_config["tp_pct"] = float(
                self.query_one("#sub-tp-pct", Input).value.strip() or 2.0)
            sub_config["tp2_pct"] = float(
                self.query_one("#sub-tp2-pct", Input).value.strip() or 10.0)
            sub_config["sub_market_long_max_leverage"] = int(float(
                self.query_one("#sub-long-max-lev", Input).value.strip() or 2))
            sub_config["exhaustion_score"] = float(
                self.query_one("#sub-exhaustion-score", Input).value.strip() or 60)
            sub_config["atr_sl_mult"] = float(
                self.query_one("#sub-atr-sl-mult", Input).value.strip() or 1.5)
            main = str(self.query_one("#sub-main-market", Select).value or "auto")
            if main == "auto":
                sub_config["main_market"] = "auto"
            else:
                sub_config["main_market"] = main
            sub_config["sub_markets_mode"] = str(
                self.query_one("#sub-markets-mode", Select).value)
            raw_list = str(self.query_one("#sub-markets-list", Input).value.strip())
            if raw_list:
                sub_config["sub_markets"] = [s.strip().upper()
                                             for s in raw_list.split(",") if s.strip()]
            else:
                sub_config["sub_markets"] = []
            # CUSTOM mode is authoritative: it only trades the operator's
            # explicit list, so auto-pick is switched off for it.
            sub_config["sub_market_auto_pick"] = (
                sub_config["sub_markets_mode"] != "custom")
            if sub_config["sub_markets_mode"] == "custom":
                if not sub_config["sub_markets"]:
                    raise ValueError(
                        "CUSTOM mode needs at least one market (or choose AUTO)")
                available = {str(m).upper() for m in self.market_options}
                if available:
                    kept = [s for s in sub_config["sub_markets"]
                            if s in available]
                    dropped = [s for s in sub_config["sub_markets"]
                               if s not in available]
                    if dropped:
                        self.notify(
                            "Unavailable on Gate, disabled: "
                            + ", ".join(dropped), severity="warning")
                    sub_config["sub_markets"] = kept
                    if not kept:
                        raise ValueError(
                            "No selected custom market is available on Gate; "
                            "switch to AUTO or pick a valid symbol")
            sub_config["min_score"] = float(
                self.query_one("#sub-min-score", Input).value.strip() or 45)

            main_cfg: dict[str, Any] = {}
            try:
                main_cfg["slot_1"] = {
                    "budget_pct": float(
                        self.query_one("#main-01-budget-pct", Input).value.strip() or 10.0),
                    "max_lev": float(
                        self.query_one("#main-01-lev", Input).value.strip() or 3.0),
                }
                main_cfg["slot_2"] = {
                    "budget_pct": float(
                        self.query_one("#main-02-budget-pct", Input).value.strip() or 30.0),
                    "max_lev": float(
                        self.query_one("#main-02-lev", Input).value.strip() or 5.0),
                }
            except (TypeError, ValueError) as exc:
                self.notify(str(exc), severity="error")
                return
        except (TypeError, ValueError) as exc:
            self.notify(str(exc), severity="error")
            return
        if not 5.0 <= sub_config["budget_pct"] <= 100.0:
            self.notify("SUB budget must be between 5 and 100%", severity="error")
            return
        if not 1.0 <= sub_config["slot_margin_pct"] <= 100.0:
            self.notify("SUB slot margin must be between 1 and 100%", severity="error")
            return
        if not 1 <= sub_config["leverage"] <= 20:
            self.notify("SUB leverage must be between 1x and 20x", severity="error")
            return
        if not 1 <= sub_config["sub_market_long_max_leverage"] <= 20:
            self.notify("SUB LONG leverage must be between 1x and 20x",
                        severity="error")
            return
        if sub_config["sub_market_long_max_leverage"] > sub_config["leverage"]:
            self.notify("SUB LONG max leverage cannot exceed SUB leverage",
                        severity="error")
            return
        if not 20 <= sub_config["train_days"] <= 120:
            self.notify("SUB training window must be 20-120 days",
                        severity="error")
            return
        self.dismiss({"schema": "vultr.governor.config.v1",
                      "tolerance": float(self.config.get("tolerance", 1.5)),
                      "direction_mode": direction_mode,
                      "entry_min_sl_pct": round(entry_min_sl_pct, 2),
                      "entry_spacing_atr": round(entry_spacing_atr, 2),
                      "entry_same_direction_gap_pct": round(entry_same_gap_pct, 2),
                      "entry_opposite_direction_gap_pct": round(
                          entry_opposite_gap_pct, 2),
                      "ladder_entry_count": ladder_entry_count,
                      "ladder_lower_band_pct": round(ladder_lower_pct, 2),
                      "ladder_upper_band_pct": round(ladder_upper_pct, 2),
                      "levels": levels,
                      "main_slots": main_cfg,
                      "market": str(self.query_one("#market-select", Select).value),
                      "sub_market": sub_config})

    def action_cancel(self) -> None:
        self.dismiss(None)


class Panel(VerticalScroll):
    def __init__(self, title: str, *, id: str, classes: str = "") -> None:
        super().__init__(id=id, classes=f"panel {classes}".strip())
        self.border_title = title


class ExecutionPanel(Panel):
    """Execution summary; double-click flattens all slots and broker positions."""

    def on_click(self, event: events.Click) -> None:
        if event.button == 1 and event.chain >= 2:
            if self.app._resolved_layout() == "compact":
                self.app._read_only_notice()
                event.stop()
                return
            self.app.run_worker(
                self.app._close_action("close_broker", force=True),
                exclusive=True)
            event.stop()


class ControlBar(Static):
    """Render persistent view and run-mode controls without button press classes."""

    def __init__(self) -> None:
        super().__init__("", id="view-toggle")
        self.layout_label = "CELL"
        self.mode_label = "DRY"

    def render(self) -> Text:
        cell = f"[bold #ffffff on #1d3a4d] CELL [/]" if self.layout_label == "CELL" else " CELL "
        grid = (f"[bold #ffffff on #1d3a4d] CONSOLIDATED [/]"
                if self.layout_label == "CONSOLIDATED" else " CONSOLIDATED ")
        live = f"[bold #ffffff on #1d3a4d] LIVE [/]" if self.mode_label == "LIVE" else " LIVE "
        dry = f"[bold #ffffff on #1d3a4d] DRY [/]" if self.mode_label == "DRY" else " DRY "
        return Text.from_markup(f"{cell} {grid} {live} {dry}")

    def on_click(self, event: events.Click) -> None:
        x = event.x
        if 0 <= x < 7:
            self.app.action_show_cell()
        elif 7 <= x < 22:
            self.app.action_show_grid()
        elif 22 <= x < 29:
            self.app.action_set_live()
        elif 29 <= x <= 33:
            self.app.action_set_dry()
        event.stop()


class ClearStatsButton(Static):
    """Clickable stats reset; the engine's double-tap guard confirms it."""

    def __init__(self) -> None:
        super().__init__(" CLEAR ", id="clear-toggle")

    def on_click(self, event: events.Click) -> None:
        self.app.action_clear_stats()
        event.stop()


class ParametersButton(Static):
    """Open the Governor tier/WR editor modal."""

    def __init__(self) -> None:
        super().__init__(" PARAMS ", id="params-toggle")

    def on_click(self, event: events.Click) -> None:
        self.app.action_open_parameters()
        event.stop()


class StrategyDeskButton(Static):
    'Toggle the Strategy Desk panel; kept beside Parameters to free board space.'

    def __init__(self) -> None:
        super().__init__(" DESK ", id="strategy-desk-toggle")

    def on_click(self, event: events.Click) -> None:
        self.app.action_toggle_strategy_desk()
        event.stop()


def _enable_tmux_autosize() -> None:
    """Force the enclosing tmux window to follow the attached client size.

    A past scripted ``resize-window`` (or a manual resize) can flip a window to
    ``window-size manual`` and ``aggressive-resize off``, which pins the board
    to a stale geometry so it never reflows when a client attaches at a
    different resolution. Re-assert the auto-size policy at global, window and
    pane scope, and disable ``manual`` sizing on every enclosing pane. This is
    idempotent and safe to call repeatedly.
    """
    if not os.getenv("TMUX"):
        return
    tmux = shutil.which("tmux")
    if not tmux:
        return
    pane = os.getenv("TMUX_PANE", "")
    def run(*args: str) -> None:
        try:
            subprocess.run([tmux, *args], check=False,
                           stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=2)
        except Exception:
            pass
    # Global: follow the newest/largest client, and let inactive windows
    # shrink to their content instead of the largest client.
    run("set-option", "-g", "window-size", "latest")
    run("set-option", "-g", "aggressive-resize", "on")
    if not pane:
        return
    # Window + the pane's own option, so a leftover ``manual`` is overridden.
    run("set-option", "-w", "-t", pane, "window-size", "latest")
    run("set-option", "-p", "-t", pane, "window-size", "latest")


class GateStrip(Static):
    """Row of colored dots summarizing every entry filter and gate.

    Each dot is a compact status light: green = open/healthy, red = blocking
    or caution, white = neutral/warming up. The label sits next to the dot so
    the strip reads at a glance directly under the title bar.
    """

    def set_indicators(self, items: list[tuple[str, str, str]]) -> None:
        """items: (label, color, state_word). Color is a hex string.

        Renders compactly as ``●LABEL value`` so every gate fits one row.
        """
        parts = []
        for label, color, word in items:
            tail = f" [#738794]{word}[/]" if word else ""
            parts.append(f"[{color}]●[/] [#c9d6e2]{label}[/]{tail}")
        self.update(Text.from_markup(" ".join(parts)))


class Board(App):
    TITLE = "V14 APEX"
    SUB_TITLE = "Trading Board"
    CSS_PATH = "board.tcss"
    BINDINGS = [
        ("q", "quit", "Quit"),
        ("r", "refresh", "Refresh"),
        ("g", "show_grid", "Consolidated"),
        ("c", "show_cell", "Cell"),
        ("v", "toggle_layout", "View"),
        ("a", "switch_ansi", "ANSI"),
        ("L", "set_live", "Live"),
        ("D", "set_dry", "Dry"),
        ("m", "run_mode", "Live/Dry"),
        ("z", "copier_testnet_mode", "Testnet signal test"),
        ("t", "toggle_strategy", "Toggle strategy"),
        ("i", "strategy_info", "Strategy info"),
        ("p", "open_parameters", "Parameters"),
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
        self._running_version = self._installed_version()
        self._restart_pending = False
        self.last_snapshot: dict[str, Any] = {}
        self.last_error = "connecting to engine"
        self.compact = False
        # Consolidated (grid) is the full dashboard: it owns the desk tabs
        # (Params | Strategy Desk | Watch Zones) and the price-reaction row.
        self.layout_mode = "grid"
        self.narrow = False
        self.strategy_sort = "default"
        self.strategy_sort_reverse = False
        self.ansi_switch_enabled = bool(os.getenv("V14_BOARD_PARENT"))

    def compose(self) -> ComposeResult:
        with Horizontal(id="control-row"):
            yield ControlBar()
            yield ClearStatsButton()
            yield ParametersButton()
            yield StrategyDeskButton()
        yield Header(show_clock=True)
        yield GateStrip("", id="gate-strip")
        with VerticalScroll(id="board"):
            with Vertical(id="grid-view"):
                with Horizontal(id="top"):
                    yield Panel("◈ MARKET", id="market", classes="market")
                    yield Panel("◆ CAPITAL", id="capital", classes="capital")
                    yield Panel("⚑ GATES", id="gates", classes="gates")
                with Horizontal(id="mid"):
                    yield ExecutionPanel("▶ EXECUTION", id="status", classes="execution")
                    yield Panel("◷ 1H CANDLES", id="chart", classes="chart")
                    yield Panel("▶ BROKER", id="broker")
                with Horizontal(id="book-row"):
                    with Vertical(id="book-left"):
                        yield Panel("▤ SLOT LEDGER", id="slots", classes="slots")
                    with Vertical(id="book-center"):
                        with Panel("◫ BOOK DEPTH BTC", id="book-depth-btc"):
                            yield Static("", id="book-depth-btc-text")
                    with Vertical(id="book-right"):
                        with Panel("⚡ PRICE REACTION", id="price-reaction"):
                            yield Static("", id="price-reaction-text")
                with Horizontal(id="phase-row"):
                    with Panel("◈ MAIN PHASE", id="phase", classes="phase-panel"):
                        yield VerticalScroll(id="phase-scroll")
                    with Panel("◈ SUB PHASE", id="phase-sub", classes="phase-panel"):
                        yield VerticalScroll(id="phase-sub-scroll")
                with TabbedContent(id="desk-tabs", initial="tab-params"):
                    with TabPane("⚙ PARAMS", id="tab-params"):
                        with Panel("⚙ GOVERNOR PARAMETERS", id="params-panel"):
                            yield Static("", id="params-text")
                    with TabPane("📋 LOGS", id="tab-logs"):
                        with Panel("📋 ENGINE LOG (sub_debug.log)", id="logs-panel"):
                            yield Static("", id="logs-text")
                    with TabPane("◉ STRATEGY DESK", id="tab-desk"):
                        yield Panel("◉ STRATEGY DESK", id="strategies")
                    with TabPane("⚡ WATCH ZONES", id="tab-watch"):
                        with Panel("⚡ PRICE REACTION WATCH ZONES", id="watch-panel"):
                            yield Static("", id="watch-text")
            with Vertical(id="compact-view"):
                with Panel("◈ SYSTEM OVERVIEW", id="overview"):
                    with Horizontal(id="overview-cols"):
                        yield Static("", id="overview-market-text", classes="summary-cell")
                        yield Static("", id="overview-capital-text", classes="summary-cell")
                        yield Static("", id="overview-status-text", classes="summary-cell")
                        yield Static("", id="overview-atr_spike-text", classes="summary-cell")
                with Panel("▶ BROKER SUMMARY", id="overview-broker"):
                    yield Static("", id="overview-broker-text", classes="summary-row")
                with Panel("🧠 GOVERNOR — POOLED SIGNAL TYPE", id="governor-compact"):
                    yield Static("", id="governor-compact-text", classes="summary-row")
                with Horizontal(id="cell-mid"):
                    yield Panel("◷ 1H CANDLES", id="chart-compact")
                    yield Panel("▤ SLOT SUMMARY", id="slots-compact")
                with Horizontal(id="cell-lower"):
                    with Panel("◉ STRATEGY DESK", id="strategies-compact"):
                        pass
                    with Panel("▶ READ-ONLY DETAILS", id="details"):
                        with TabbedContent(id="detail-tabs", initial="tab-broker"):
                            with TabPane("⚑ GATES", id="tab-gates"):
                                yield Panel("⚑ GATE DETAILS", id="gates-compact")
                            with TabPane("▶ BROKER", id="tab-broker"):
                                yield Panel("▶ BROKER", id="broker-compact")
                            with TabPane("▶ EXECUTION", id="tab-execution"):
                                yield Panel("▶ EXECUTION / GATES", id="status-compact",
                                            classes="execution")
                            with TabPane("▤ SLOTS", id="tab-slots"):
                                yield Panel("▤ SLOT LEDGER", id="slots-detail")
                            with TabPane("◷ EVENTS", id="tab-events"):
                                yield Panel("◷ EVENT STREAM", id="events-compact")
        yield Static("", id="footerbar")
        yield Static("", id="shortcut-footer")

    def on_mount(self) -> None:
        _enable_tmux_autosize()
        self._build_tables()
        self._sync_layout()
        self.set_interval(self.interval, self.refresh_snapshot)
        self.refresh_snapshot()

    def on_resize(self, event) -> None:
        self._sync_layout()
        # Re-render immediately at the new geometry so wide panels reflow
        # instead of keeping the previous terminal's column layout.
        if self.last_snapshot:
            try:
                self._render(self.last_snapshot)
            except Exception:
                pass

    def _sync_layout(self) -> None:
        # Below ~120 columns the side-by-side Cell panes squeeze the tables
        # into wrapped rows that read like oversized text. Give the desk the
        # full width and drop the secondary details pane there.
        self.narrow = self.size.width <= 120
        compact = self._resolved_layout() == "compact"
        compact_chrome = compact or self.narrow
        try:
            self.screen.set_class(compact_chrome, "compact")
            self.screen.set_class(self.size.height <= 34, "short")
            self.screen.set_class(self.narrow, "narrow")
        except Exception:
            pass
        headers = self.query(Header)
        if headers:
            headers.first().display = not compact_chrome
        self.compact = compact
        try:
            # The DESK control opens the Strategy Desk tab (grid view) from
            # either layout, so it must stay visible in compact mode too.
            self.query_one("#strategy-desk-toggle").display = True
        except Exception:
            pass
        self._size_strategy_desk()
        self._apply_layout_mode()

    def _size_strategy_desk(self) -> None:
        """Give the compact Strategy Desk a 15-row view and a scrollable tail."""
        try:
            panel = self.query_one("#strategies-compact", Panel)
        except Exception:
            return
        if self._resolved_layout() != "compact":
            panel.styles.height = "1fr"
            panel.styles.max_height = None
            return
        # Keep 15 data rows when the terminal has room. Otherwise let the
        # desk flex into the remaining space; its table scrolls internally,
        # so the details tabs and bottom controls always stay visible.
        height = STRATEGY_DESK_CHROME + MAX_STRATEGY_DESK_ROWS
        panel.styles.height = height
        panel.styles.min_height = height
        panel.styles.max_height = height

    def _build_tables(self) -> None:
        for panel_id in ("market", "capital", "gates", "status", "chart",
                         "chart-compact", "broker", "broker-compact"):
            self.query_one(f"#{panel_id}", Panel).mount(
                Static("", id=f"{panel_id}-text"))
        self.query_one("#phase-scroll", VerticalScroll).mount(
            Static("", id="phase-text"))
        self.query_one("#phase-sub-scroll", VerticalScroll).mount(
            Static("", id="phase-sub-text"))
        for panel_id in ("gates-compact", "status-compact", "events-compact"):
            self.query_one(f"#{panel_id}", Panel).mount(
                Static("", id=f"{panel_id}-text"))
        slots = self.query_one("#slots", Panel)
        table = SlotTable(id="slot-table", zebra_stripes=True, show_cursor=True,
                          cell_padding=0)
        for label, width, align in SLOT_COLUMNS:
            table.add_column(_align(label, width, align), key=label, width=width)
        slots.mount(table)

        strategies = self.query_one("#strategies", Panel)
        strategy_table = StrategyTable(id="strategy-table", zebra_stripes=True,
                                       show_cursor=True, cell_padding=0)
        for label, width, align in STRATEGY_COLUMNS:
            strategy_table.add_column(_align(label, width, align), key=label, width=width)
        strategies.mount(strategy_table)
        slots_compact = self.query_one("#slots-compact", Panel)
        slots_compact_table = SlotTable(id="slot-table-compact", zebra_stripes=True,
                                        show_cursor=True, cell_padding=0)
        for label, width, align in COMPACT_SLOT_COLUMNS:
            slots_compact_table.add_column(_align(label, width, align), key=label, width=width)
        slots_compact.mount(slots_compact_table)
        slots_detail = self.query_one("#slots-detail", Panel)
        slots_detail_table = SlotTable(id="slot-table-detail", zebra_stripes=True,
                                       show_cursor=True, cell_padding=0)
        for label, width, align in COMPACT_SLOT_COLUMNS:
            slots_detail_table.add_column(_align(label, width, align), key=label, width=width)
        slots_detail.mount(slots_detail_table)
        strategies_compact = self.query_one("#strategies-compact", Panel)
        strategy_compact_table = StrategyTable(id="strategy-table-compact",
                                               zebra_stripes=True, show_cursor=True,
                                               cell_padding=0)
        for label, width, align in COMPACT_STRATEGY_COLUMNS:
            strategy_compact_table.add_column(_align(label, width, align), key=label, width=width)
        strategies_compact.mount(strategy_compact_table)
        self.set_interval(1.0, self._update_clock)

    def _update_clock(self) -> None:
        self._restart_after_update()
        # Re-assert tmux auto-size periodically so a stray manual resize or a
        # fresh client attach reflows the board instead of pinning a stale size.
        now = time.monotonic()
        if now - getattr(self, "_last_autosize", 0.0) >= 5.0:
            self._last_autosize = now
            _enable_tmux_autosize()
        data = self.last_snapshot
        if not data:
            return
        self._render_footer(data)

    @staticmethod
    def _installed_version() -> str:
        try:
            return (PROJECT_ROOT / "VERSION").read_text(
                encoding="utf-8").strip()
        except OSError:
            return ""

    def _restart_after_update(self) -> None:
        """Re-exec the Board once the updater installs a newer release.

        The updater hot-swaps files while this process keeps running the old
        Python modules. Replacing the process in place loads the new Board code
        without disturbing an attached tmux client or the trading engine.
        """
        if self._restart_pending:
            return
        installed = self._installed_version()
        if not _is_newer_version(installed, self._running_version):
            return
        board = PROJECT_ROOT / "v14_board.py"
        if not board.is_file():
            return
        self._restart_pending = True
        args = [
            sys.executable,
            str(board),
            "--socket", self.sock_path,
            "--interval", str(self.interval),
            "--layout", self._resolved_layout(),
        ]
        try:
            os.execv(sys.executable, args)
        except OSError as exc:
            self._restart_pending = False
            self.notify(f"Board update ready; restart failed: {exc}",
                        severity="error")

    def _active_strategy_table(self) -> DataTable | None:
        widget_id = ("#strategy-table-compact" if self._resolved_layout() == "compact"
                     else "#strategy-table")
        try:
            return self.query_one(widget_id, DataTable)
        except Exception:
            return None

    def action_toggle_layout(self) -> None:
        self._set_layout("grid" if self._resolved_layout() == "compact" else "compact")

    def action_show_grid(self) -> None:
        self._set_layout("grid")

    def action_show_cell(self) -> None:
        self._set_layout("compact")

    def _set_layout(self, layout: str) -> None:
        self.layout_mode = "grid" if layout == "grid" else "compact"
        self._sync_layout()
        if self.last_snapshot:
            # The previous view was zero-sized while hidden. Repaint only on
            # an explicit view change so the newly visible Broker/tables fill
            # immediately instead of waiting for the next engine snapshot.
            self.call_after_refresh(self._repaint)
        label = "CONSOLIDATED" if self.layout_mode == "grid" else "CELL"
        self.notify(f"View: {label}", severity="information")

    def _repaint(self) -> None:
        """Repaint the current snapshot in the newly active view."""
        if self.last_snapshot:
            self._render(self.last_snapshot)

    def _resolved_layout(self) -> str:
        return "grid" if self.layout_mode == "grid" else "compact"

    def _read_only_notice(self) -> None:
        self.notify("Cell view is read-only; press G for Consolidated trading controls",
                    severity="information")

    def action_switch_ansi(self) -> None:
        """Ask the parent engine to return to its ANSI dashboard."""
        if not self.ansi_switch_enabled:
            self.notify("Set V14_ANSI_CONSOLE=1 to use ANSI from a standalone Board",
                        severity="information")
            return
        self.exit(result="ansi", return_code=42)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        pass

    def _apply_layout_mode(self) -> None:
        layout = self._resolved_layout()
        try:
            self.screen.set_class(layout == "compact", "view-compact")
            self.screen.set_class(layout == "grid", "view-grid")
        except Exception:
            pass
        self._apply_control_state(data=self.last_snapshot or None)

    def _apply_control_state(self, data: dict[str, Any] | None = None) -> None:
        layout = self._resolved_layout()
        try:
            bar = self.query_one("#view-toggle", ControlBar)
            bar.layout_label = "CELL" if layout == "compact" else "CONSOLIDATED"
            bar.mode_label = ("DRY" if data is None or data.get("dry_run")
                              else "LIVE")
            bar.refresh()
        except Exception:
            pass

    def _query_text(self, widget_id: str, value: Any) -> None:
        targets = [widget_id]
        if widget_id in ("market", "capital", "status", "atr_spike"):
            targets.append(f"overview-{widget_id}")
        if widget_id in ("gates", "events"):
            targets.append(f"{widget_id}-compact")
        if widget_id == "chart":
            targets.append("chart-compact")
        if widget_id == "broker":
            targets.append("broker-compact")
        for target in targets:
            try:
                widget = self.query_one(f"#{target}-text", Static)
            except Exception:
                try:
                    widget = self.query_one(f"#{target}", Static)
                except Exception:
                    continue
            widget.update(value)

    def refresh_snapshot(self) -> None:
        data = snapshot(self.sock_path)
        # Retry several times before declaring the engine link lost, so brief
        # socket blips (engine restart, drift check) don't flicker the whole
        # board offline.
        attempts = 0
        max_attempts = int(os.getenv("V14_BOARD_RECONNECT_ATTEMPTS", "10"))
        retry_delay = float(os.getenv("V14_BOARD_RECONNECT_DELAY", "0.5"))
        while data.get("status") != "ok" and attempts < max_attempts:
            attempts += 1
            self._query_text("footerbar", Text.from_markup(
                f"[#e6edf3]reconnecting to engine ({attempts}/{max_attempts})...[/]"))
            time.sleep(retry_delay)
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
            "[#738794]R retry · [/]"))
        self.sub_title = "LINK LOST"

    def _render(self, data: dict[str, Any]) -> None:
        self.last_snapshot = data
        self.sub_title = f"{data.get('market', '?')} | {data.get('engine_version', '?')}"
        self._render_market(data)
        self._render_atr_spike(data)
        self._render_chart(data)
        self._render_capital(data)
        self._render_status(data)
        self._render_broker(data)
        self._render_gates(data)
        self._render_slots(data)
        self._render_book_depth(data)
        self._render_price_reaction(data)
        self._render_phase(data)
        self._render_params(data)
        self._render_logs(data)
        self._render_watch_zones(data)
        self._render_governor(data)
        self._render_gate_strip(data)
        self._render_strategies(data)
        self._render_events(data)
        if self.compact:
            self._render_compact_events(data)
        self._render_footer(data)

    def _render_atr_spike(self, data: dict[str, Any]) -> None:
        """Render the 15m ATR spike monitor into SYSTEM OVERVIEW."""
        phase_confirmation = data.get("phase_confirmation") or {}
        line = _phase_atr_spike_line(phase_confirmation)
        try:
            self._query_text("atr_spike", Text.from_markup(line))
        except Exception:
            pass

    def _atr_spike_kv(self, data: dict[str, Any]) -> str:
        """ATR spike key-value for the grid MARKET panel."""
        phase_confirmation = data.get("phase_confirmation") or {}
        state = str(phase_confirmation.get("atr_state") or "NO_DATA").strip().upper()
        spiked = bool(phase_confirmation.get("atr_spike", False))
        direction = str(phase_confirmation.get("atr_direction") or "neutral").strip().lower()
        magnitude = phase_confirmation.get("atr_magnitude")
        atr_pct = phase_confirmation.get("atr_atr_pct")
        try:
            mag = float(magnitude)
        except (TypeError, ValueError):
            mag = 0.0
        try:
            pct = float(atr_pct)
        except (TypeError, ValueError):
            pct = 0.0
        slope_pct = phase_confirmation.get("atr_slope_pct")
        slope_stiff = bool(phase_confirmation.get("atr_slope_stiff", False))
        try:
            slope = float(slope_pct)
        except (TypeError, ValueError):
            slope = 0.0
        if state == "NO_DATA":
            return "[#738794]NO DATA[/]"
        if direction == "long":
            arrow = "[#58d68d]▲[/]"
            col = STATUS_GREEN
        elif direction == "short":
            arrow = "[#ef6b6b]▼[/]"
            col = STATUS_RED
        else:
            arrow = "[#738794]─[/]"
            col = STATUS_WHITE
        tag = "SPIKE" if spiked else "watch"
        tag_col = (STATUS_RED if direction == "short" else STATUS_GREEN)             if state == "ATR_SPIKE" else (
                STATUS_ORANGE if state == "ATR_ELEVATED" else STATUS_WHITE)
        stiff_tag = "stiff" if slope_stiff else "flat"
        return (f"{arrow} [{col}]{tag}[/] "
                f"[{tag_col}]{mag:.2f}x · {pct:.2f}% · slope {slope:+.2f}% ({stiff_tag})[/]")

    def _render_market(self, data: dict[str, Any]) -> None:
        price = float(data.get("price") or 0.0)
        vwap = float(data.get("vwap") or 0.0)
        vwap_diff = ((price / vwap - 1.0) * 100.0) if vwap > 0 else 0.0
        price_col = "#8fd7ff"
        vwap_col = "#5aa9ff" if vwap_diff >= 0 else "#ef6b6b"
        rsi = float(data.get("rsi_1h") or 0)
        rsi_col = "#ef6b6b" if rsi <= 20 or rsi > 70 else "#e6edf3" if rsi <= 30 else "#5aa9ff"
        if self.compact:
            chart = data.get("chart") or []
            valid = [row for row in chart if len(row) >= 4]
            last = float(valid[-1][3]) if valid else price
            spark = _chart_markup(valid[-5:])
            lines = [
                f"[bold {price_col}]{_money(price, digits=0)}[/] "
                f"[#738794]VW[/] {_money(vwap, digits=0)} "
                f"[{vwap_col}]{_pct(vwap_diff, digits=1)}[/]",
                f"[#738794]RSI[/] [{rsi_col}]{rsi:.0f}[/] "
                f"[#738794]ADX[/] {float(data.get('adx_1h') or 0):.0f} "
                f"[#738794]ATR[/] {float(data.get('atr_1h') or 0):.1f}",
                spark,
            ]
            self._query_text("market", Text.from_markup("\n".join(lines)))
            return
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
            _kv("ATR SPIKE", self._atr_spike_kv(data)) + "  " +
            _kv("BUILD", _markup(data.get('build_date')) or "—"),
        ]
        sm = data.get("sub_market") or {}
        if sm:
            active = str(sm.get("active_market") or data.get("market") or "?")
            main = str(sm.get("main_market") or "—")
            active_sub = str(sm.get("active_sub_market")
                             or sm.get("picked_market") or "—")
            snipe = "ON" if sm.get("auto_snipe") else "OFF"
            snipe_col = "#5aa9ff" if sm.get("auto_snipe") else "#738794"
            mode = str(sm.get("mode") or "auto")
            sub_direction, _sub_side = _sub_direction_summary(sm)
            lines.append(
                f"[#738794]MAIN ACTIVE[/] [{price_col}]{active}[/]   "
                f"[#738794]SUB ACTIVE[/] {active_sub}   "
                f"[#738794]SUB DIR[/] {sub_direction}   "
                f"[#738794]MAIN BOOK[/] {main}   "
                f"[#738794]SNIPE[/] [{snipe_col}]{snipe}[/] [#738794]{_markup(mode)}[/]"
            )
            top = list((sm.get("scan") or {}).items())[:3]
            if top:
                top_str = "  ".join(
                    f"{str(info.get('side') or '').upper()[:1]} "
                    f"{sym}:{info.get('score', 0):.0f}"
                    f"{'!' if info.get('exhausted') else ''}"
                    for sym, info in top if isinstance(info, dict))
                lines.append(f"[#738794]TOP RANKED[/] {top_str}")
            sub_id = str(sm.get("active_sub_id") or sm.get("picked_sub_id") or "—")
            roll_id = str(sm.get("active_roll_id") or "—")
            sub_market = str(sm.get("active_sub_market") or sm.get("picked_market") or "waiting")
            exh = float(sm.get("picked_exhaustion", 0.0) or 0.0)
            exhausted = bool(sm.get("picked_exhausted"))
            exh_col = STATUS_RED if exhausted else STATUS_WHITE
            exh_reasons = ", ".join(str(x) for x in (sm.get("picked_exhaust_reasons") or []))
            lines.append(
                f"[#738794]SUB ROLL[/] [{price_col}]{sub_id}[/] {roll_id}  "
                f"{sub_market}  [#738794]EXH[/] [{exh_col}]{exh:.0f}"
                f"{' ⚠' if exhausted else ''}[/]"
                f"{(' ' + exh_reasons) if exh_reasons else ''}")
            train_line = _sub_training_line(sm)
            if train_line:
                lines.append(train_line)
            slots = sm.get("slots") or {}
            open_slots = {k: v for k, v in slots.items()
                          if v.get("status") == "open"}
            if open_slots:
                slot_lines = []
                for sn in sorted(open_slots, key=int):
                    sv = open_slots[sn]
                    mkt = str(sv.get("market", "-"))
                    pnl = float(sv.get("unrealized_pnl", 0.0) or 0.0)
                    pnl_col = "#5aa9ff" if pnl >= 0 else "#ef6b6b"
                    slot_lines.append(
                        f"[#738794]{_sub_slot_label(sn)}[/] {mkt} "
                        f"[{pnl_col}]{pnl:+.2f}[/]")
                lines.append("[#738794]SUB SLOTS[/] " + "  ".join(slot_lines))
            elif sm.get("slots_open_count", 0) == 0 and sm.get("slots"):
                lines.append("[#738794]SUB SLOTS[/] all empty (SUB-01..SUB-03)")
        lines.extend(self._chart_lines(data))
        self._query_text("market", Text.from_markup("\n".join(lines)))

    def _fear_greed_line(self, data: dict[str, Any]) -> str:
        """Render Fear & Greed Index with a color matching the regime."""
        fg = data.get("fear_greed") or {}
        value = fg.get("value")
        classification = str(fg.get("value_classification") or "unknown")
        if value is None:
            return "[#738794]—[/]  [#738794]" + classification + "[/]"
        value = int(value)
        if value >= 75:
            color = STATUS_RED      # extreme greed = red (caution)
        elif value >= 55:
            color = STATUS_WHITE    # greed = neutral
        elif value >= 25:
            color = STATUS_BLUE     # fear = blue (buying opportunity)
        else:
            color = STATUS_RED      # extreme fear = red
        return f"[{color}]● {value} {classification}[/]"

    def _liquidation_line(self, data: dict[str, Any]) -> str:
        """Render the 24h long/short liquidation split and the favored side.

        When long liquidations dominate, the forced-selling flush favors
        shorts; the aligned side is shown as ALLOW and the opposing side as
        BLOCK.
        """
        liq = data.get("liquidation") or {}
        if not liq.get("enabled"):
            return "[#738794]off[/]"
        total = float(liq.get("total_24h") or 0.0)
        if total <= 0:
            return "[#738794]warming up[/]"
        long_share = float(liq.get("long_dominance") or 0.5) * 100.0
        short_share = 100.0 - long_share
        favored = str(liq.get("favored_side") or "")
        if favored == "short":
            state, color = "SHORTS ALLOW", STATUS_BLUE
        elif favored == "long":
            state, color = "LONG PRIORITY / SHORT PROBE", STATUS_WHITE
        else:
            state, color = "BALANCED", STATUS_WHITE
        return (f"[#ef6b6b]L {long_share:.0f}%[/] "
                f"[#5aa9ff]S {short_share:.0f}%[/] "
                f"[{color}]{state}[/]")

    def _depth_line(self, data: dict[str, Any]) -> str:
        """Render whole-number order-book depth inside the +/-20% band."""
        depth = data.get("depth") or {}
        if not depth.get("enabled"):
            return "[#738794]off[/]"
        if float(depth.get("updated") or 0) <= 0:
            return "[#738794]warming up[/]"
        bid = float(depth.get("bid_usd") or 0.0)
        ask = float(depth.get("ask_usd") or 0.0)
        imbalance = float(depth.get("imbalance") or 0.0) * 100.0
        thin = str(depth.get("thin_side") or "")
        vacuum = str(depth.get("vacuum_side") or "")
        if vacuum:
            state, color = f"VACUUM {vacuum.upper()}", "#ef6b6b"
        elif thin:
            state, color = f"THIN {thin.upper()}", "#ef6b6b"
        else:
            state, color = "DEPTH OK", "#5aa9ff"
        col = "#5aa9ff" if imbalance >= 0 else "#ef6b6b"
        profile = depth.get("book_profile") or {}
        bias = str(profile.get("bias_side") or "")
        strength = float(profile.get("bias_strength") or 0.0) * 100.0
        mom = float(profile.get("book_momentum") or 0.0) * 100.0
        wd = float(profile.get("wall_distance_pct") or 0.0) * 100.0
        ws = str(profile.get("wall_side") or "")
        bo = bool(profile.get("breakout"))
        bo_side = str(profile.get("breakout_side") or "")
        bias_txt = f"[{col}]{bias.upper()} {strength:.0f}%[/]" if bias else ""
        mom_txt = f"mom {mom:+.0f}%"
        wall_txt = f"wall {ws} {wd:.0f}%" if ws else ""
        bo_txt = f"BO {bo_side.upper()}!" if bo else ""
        extras = " ".join(x for x in [bias_txt, wall_txt, mom_txt, bo_txt] if x)
        return (f"[#5aa9ff]B ${bid/1e6:.1f}M[/] "
                f"[#ef6b6b]A ${ask/1e6:.1f}M[/] "
                f"[{col}]{imbalance:+.0f}%[/] "
                f"[{color}]{state}[/] "
                f"{extras}")

    def _tp_room_line(self, data: dict[str, Any]) -> str:
        """Show whether the visible book has room for the nearest target."""
        depth = data.get("depth") or {}
        room = depth.get("tp_room") or {}
        if not room.get("enabled"):
            return "[#738794]off[/]"
        return (f"[#738794]BLOCK <{float(room.get('min_clear_pct', 0))*100:.0f}%[/] "
                f"[#738794]FULL >{float(room.get('full_clear_pct', 0))*100:.0f}%[/] "
                f"[#738794]MIN {float(room.get('min_scale', 0))*100:.0f}%[/]")

    def _book_profile_line(self, data: dict[str, Any]) -> str:
        """Show book-profile conviction color: bias, wall distance,
        momentum, and breakout timing."""
        depth = data.get("depth") or {}
        profile = depth.get("book_profile") or {}
        if not profile.get("ok"):
            return "[#738794]book profile off[/]"
        bias = str(profile.get("bias_side") or "")
        strength = float(profile.get("bias_strength") or 0.0) * 100.0
        imbalance = float(profile.get("imbalance") or 0.0) * 100.0
        wall_dist = float(profile.get("wall_distance_pct") or 0.0) * 100.0
        wall_side = str(profile.get("wall_side") or "")
        momentum = float(profile.get("book_momentum") or 0.0) * 100.0
        breakout = str(profile.get("breakout_side") or "")
        breakout_active = bool(profile.get("breakout"))
        col = "#5aa9ff" if imbalance >= 0 else "#ef6b6b"
        bias_text = f"[{col}]{bias.upper()} {strength:.0f}%[/]" if bias else ""
        bt_text = f"{breakout.upper()}!" if breakout_active else ""
        return (f"[{col}]{imbalance:+.0f}%[/] "
                f"[{bias_text}] "
                f"wall {wall_side} {wall_dist:.0f}% "
                f"mom {momentum:+.0f}% "
                f"{bt_text}")

    def _render_capital(self, data: dict[str, Any]) -> None:
        totals = data.get("totals") or {}
        broker = data.get("broker") or {}
        equity = float(data.get("equity") or 0.0)
        realized = float(totals.get("realized") or 0.0)
        daily = float(totals.get("daily") or 0.0)
        upnl = float(totals.get("upnl") or 0.0)
        sub_upnl = float(broker.get("sub_upnl") or 0.0)
        sub_notional = float(broker.get("sub_notional") or 0.0)
        sub_margin = float(broker.get("sub_margin") or 0.0)
        sub_open = (int(broker.get("sub_short_open") or 0)
                    + int(broker.get("sub_long_open") or 0))
        net_upnl = float(broker.get("upnl")
                         if broker.get("upnl") is not None else upnl)
        net_upnl_pct = (net_upnl / equity * 100.0 if equity > 0 else
                        float(broker.get("upnl_pct") or 0.0))
        daily_pct = float(totals.get("daily_pct") or 0.0)
        if "daily_pct" not in totals:
            daily_pct = daily / equity * 100.0 if equity > 0 else 0.0
        closed = int(totals.get("closed_trades") or 0)
        wins = int(totals.get("win_trades") or 0)
        wr = wins / closed * 100.0 if closed else 0.0
        start = float(data.get("start_equity") or 0.0)
        start_margin = float(data.get("start_margin") or 0.0)
        rpnl = (equity - start if data.get("start_equity_set") and start > 0
                else float(data.get("rpnl", realized)))
        rpnl_pct = float(data.get("rpnl_pct") or 0.0)
        if "rpnl_pct" not in data:
            if data.get("start_margin_set") and start_margin > 0:
                rpnl_pct = rpnl / start_margin * 100.0
            elif data.get("start_equity_set") and start > 0:
                rpnl_pct = rpnl / start * 100.0
        notional = float(totals.get("notional") or 0.0)
        max_notional = float(totals.get("max_notional") or 0.0)
        util = float(totals.get("notional_util_pct") or 0.0)
        def col(value: float) -> str:
            return "#5aa9ff" if value >= 0 else "#ef6b6b"
        if self.compact:
            lines = [
                f"[bold #8fd7ff]{_money(equity)}[/] "
                f"[#738794]FREE[/] {_money(data.get('free_margin'), digits=0)}",
                f"[#738794]RPNL[/] [{col(rpnl)}]{float(rpnl):+,.0f}[/] "
                f"[#738794]({_pct(rpnl_pct)})[/] "
                f"[#738794]DAY[/] [{col(daily)}]{float(daily):+,.0f} ({_pct(daily_pct)})[/] "
                f"[#738794]NET UPNL[/] [{col(net_upnl)}]{float(net_upnl):+,.0f} ({_pct(net_upnl_pct)})[/] "
                f"[#738794]W[/] {wr:.0f}%"
                f"{f'  [#738794]SUB[/] [{col(sub_upnl)}]{float(sub_upnl):+,.0f}[/]' if sub_open else ''}",
            ]
            self._query_text("capital", Text.from_markup("\n".join(lines)))
            return
        upnl_break = _kv("NET UPNL", f"[{col(net_upnl)}]{_money(net_upnl, True)} ({_pct(net_upnl_pct)})[/]") + "  " + \
            _kv("MAIN", f"[{col(upnl)}]{_money(upnl, True)}[/]")
        if sub_open:
            upnl_break += "  " + _kv("SUB", f"[{col(sub_upnl)}]{_money(sub_upnl, True)}[/]")
        total_notional = notional + sub_notional
        total_util = (total_notional / max_notional * 100.0
                      if max_notional > 0 else util)
        used_total = float(totals.get('margin') or 0.0) + sub_margin
        lines = [
            f"[bold #8fd7ff]{_money(equity)}[/]  [#738794]free[/] {_money(data.get('free_margin'))}",
            _kv("RPNL", f"[{col(rpnl)}]{_money(rpnl, True)} ({_pct(rpnl_pct)})[/]"),
            _kv("TODAY", f"[{col(daily)}]{_money(daily, True)} ({_pct(daily_pct)})[/]") + "  " +
            _kv("WIN", f"{wr:.1f}% ({wins}/{closed})"),
            upnl_break,
            _kv("START", _money(start)) + "  " + _kv("USED", _money(used_total)),
            _kv("NOTION", f"{_money(total_notional)}/{_money(max_notional)} {total_util:.0f}%"),
        ]
        self._query_text("capital", Text.from_markup("\n".join(lines)))

    @staticmethod
    def _price_reaction_line(data: dict[str, Any]) -> str:
        pr = data.get("price_reaction") or {}
        if not pr or not pr.get("enabled"):
            return "[#738794]⚡ REACTION[/] [#888888]off[/]"
        price = float(data.get("price") or 0.0)
        zone = float(pr.get("zone_center") or 0.0)
        bias = str(pr.get("bias") or "NEUTRAL")
        approach = str(pr.get("approach_dir") or "FLAT")
        in_zone = bool(pr.get("in_zone"))
        confirm = float(pr.get("confirmation_score") or 0.0)
        source = str(pr.get("source") or "LEARNED")
        bias_col = "#54d18c" if bias == "SUPPORT" else "#ef6b6b" if bias == "RESISTANCE" else "#e2b34b"
        dist = ((price - zone) / zone * 100.0) if (price > 0 and zone > 0) else 0.0
        state = "IN" if in_zone else "out"
        confirms = bool(pr.get("current_confirms_learned"))
        conf_tag = "\u2713" if confirms else "\u2717"
        conf_col = "#54d18c" if confirms else "#ef6b6b"
        next_text = ""
        next_center = pr.get("next_lower_center")
        if next_center is not None:
            try:
                next_center = float(next_center)
                reach = pr.get("next_lower_reach_probability")
                reach_text = (f"{float(reach) * 100:.0f}%"
                              if reach is not None else "n/a")
                next_text = f" [#738794]↓{next_center:.2f} R{reach_text}[/]"
            except (TypeError, ValueError):
                next_text = ""
        return (f"[#738794]⚡ REACTION[/] [{bias_col}]{bias[:4]}[/] {zone:.2f} "
                f"[#738794]{source[:4]}[/] "
                f"[{conf_col}]cur{conf_tag}[/] "
                f"[#738794]{state} {dist:+.1f}%[/] "
                f"[#738794]conf[/] {confirm:.2f} {approach}{next_text}")

    def _render_status(self, data: dict[str, Any]) -> None:
        funnel = data.get("funnel") or {}
        score = sum(bool(funnel.get(k)) for k in ("candle", "sweep", "volume", "m15"))
        steps = " ".join(
            f"{label}{'✓' if funnel.get(key) else '·'}"
            for label, key in (("C", "candle"), ("S", "sweep"), ("V", "volume"), ("15m", "m15"))
        )
        macro_ok = bool(data.get("macro_pass"))
        gate_ok = bool(data.get("entry_gate_ok"))
        macro = "#5aa9ff" if macro_ok else "#e6edf3"
        gate = "#5aa9ff" if gate_ok else "#ef6b6b"
        waiting = list(data.get("waiting") or [])
        wait_text = ", ".join(_plain(item.get("strat", item)) for item in waiting) or "none"
        long_data = data.get("long") or {}
        if self.compact:
            mode = "DRY" if data.get("dry_run") else "LIVE"
            lines = [
                f"[#738794]MACRO[/] [{macro}]{'OPEN' if macro_ok else 'FILT'}[/] "
                f"[#738794]ENTRY[/] [{gate}]{'PASS' if gate_ok else 'BLOCK'}[/] "
                f"[#738794]FNL[/] {score}/4",
                " ".join(f"{label}{'✓' if funnel.get(key) else '·'}"
                         for label, key in (("C", "candle"), ("S", "sweep"),
                                            ("V", "volume"), ("15m", "m15"))),
                _signal_summary_line(data),
                (lambda sh: f"[#738794]SHADOW[/] L={int(sh.get('long') or 0)} "
                 f"S={int(sh.get('short') or 0)} Total={int(sh.get('active') or 0)}"
                 f"/{int(sh.get('max') or 0)}")(data.get("shadow") or {}),
                self._price_reaction_line(data),
            ]
            text = Text.from_markup("\n".join(lines))
            self._query_text("status", text)
            self._query_text("status-compact", text)
            return
        shadow = data.get("shadow") or {}
        sh_active = int(shadow.get("active") or 0)
        sh_long = int(shadow.get("long") or 0)
        sh_short = int(shadow.get("short") or 0)
        sh_max = int(shadow.get("max") or 0)
        shadow_line = (f"👻 [#738794]SHADOW[/] L={sh_long} S={sh_short} "
                       f"Total={sh_active}/{sh_max}")
        dm = data.get("data") or {}
        data_line = (
            f"🗄️ [#738794]DATA[/] saved={int(dm.get('saved') or 0)} "
            f"kept={int(dm.get('clean_kept') or 0)} "
            f"clean={int(dm.get('clean_dropped') or 0)} "
            f"rows={int(dm.get('rows') or 0)} "
            f"(L{int(dm.get('live') or 0)}/P{int(dm.get('paper') or 0)}"
            f"/S{int(dm.get('shadow') or 0)}) "
            f"telem={int(dm.get('telemetry') or 0)}")
        lines = [
            _kv("MACRO", f"[{macro}]{'🟢 OPEN' if macro_ok else '🟡 FILTERED'}[/]") + "  " +
            _kv("ENTRY", f"[{gate}]{'🟢 PASS' if gate_ok else '🔴 BLOCK'}[/]") + "  " +
            _kv("FUNNEL", f"🧭 {score}/4 {steps}"),
            _signal_summary_line(data),
            shadow_line,
            data_line,
            *_gov_dashboard_lines(data),
            _kv("GATE", f"[#ef6b6b]{'🚧 ' + _markup(data.get('entry_gate_reason')) if data.get('entry_gate_reason') else '✅ all filters pass'}[/]"),
            _kv("LONG", "🟢 ACTIVE" if data.get('long_active') else "⚪ STANDBY") + "  " +
            _kv("OPEN", f"📌 {data.get('occupied_count', 0)}") + "  " +
            _kv("WAIT", f"⏳ {len(waiting)} {wait_text}") + "  " +
            _kv("LPNL", f"💰 {_money(long_data.get('upnl'), True)}"),
        ]
        self._query_text("status", Text.from_markup("\n".join(lines)))

    def _render_broker(self, data: dict[str, Any]) -> None:
        """Render the exchange-facing broker summary shared by both views."""
        broker = data.get("broker") or {}
        totals = data.get("totals") or {}
        mode = _plain(broker.get("mode")) or ("DRY" if data.get("dry_run") else "LIVE")
        market = _plain(broker.get("market")) or _plain(data.get("market")) or "—"
        long_open = int(broker.get("long_open") or 0)
        short_open = int(broker.get("short_open") or 0)
        contracts = float(broker.get("contracts") or 0.0)
        notional = float(broker.get("notional") or totals.get("notional") or 0.0)
        margin = float(broker.get("margin") or totals.get("margin") or 0.0)
        free = float(data.get("free_margin") or 0.0)
        upnl = float(broker.get("upnl") if broker.get("upnl") is not None
                     else totals.get("upnl") or 0.0)
        slots = ", ".join(f"{slot:02d}" for slot in (broker.get("slots") or []) if slot)
        color = "#5aa9ff" if upnl >= 0 else "#ef6b6b"
        mode_color = "#e6edf3" if mode == "DRY" else "#ef6b6b"
        cond_orders = int(broker.get("conditional_orders") or 0)
        tracked = int(broker.get("tracked_stops") or 0)
        sub_short_open = int(broker.get("sub_short_open") or 0)
        sub_notional = float(broker.get("sub_notional") or 0.0)
        sub_upnl = float(broker.get("sub_upnl") or 0.0)
        # Risk colour: green if at/below the tracked stops (healthy), yellow if
        # slightly over, red if heavily stacked (the 100-order incident).
        if cond_orders <= max(tracked, 1) + 1:
            cond_color = "#5aa9ff"
        elif cond_orders <= 10:
            cond_color = "#e6edf3"
        else:
            cond_color = "#ef6b6b"
        cond_text = (f"[{cond_color}]{cond_orders}[/]"
                     f"[#738794]/tracked {tracked}[/]")
        if self.compact:
            lines = [
                f"[{mode_color}]{mode}[/] [bold]{_markup(market)}[/] "
                f"[#738794]LONG[/] {long_open} [#738794]SHORT[/] {short_open} "
                f"[#738794]QTY[/] {contracts:.2f}"
                f"{f'  [#738794]SUB[/] {sub_short_open}' if sub_short_open else ''}",
                f"[#738794]NOTIONAL[/] {_money(notional, digits=0)} "
                f"[#738794]MARGIN[/] {_money(margin, digits=0)} "
                f"[#738794]FREE[/] {_money(free, digits=0)}",
                f"[#738794]UPNL[/] [{color}]{_money(upnl, True)}[/] "
                f"[#738794]SLOTS[/] {_markup(slots) or 'none'}",
                f"[#738794]COND ORDERS[/] {cond_text}",
            ]
            self._query_text("broker-compact", Text.from_markup("\n".join(lines)))
            try:
                self.query_one("#overview-broker-text", Static).update(
                    Text.from_markup("  ".join(lines[:3])))
            except Exception:
                pass
            return
        lines = [
            f"[{mode_color}]{mode}[/] [bold]{_markup(market)}[/]  "
            f"[#738794]LONG[/] {long_open}  [#738794]SHORT[/] {short_open}  "
            f"[#738794]CONTRACTS[/] {contracts:.2f}"
            f"{f'  [#738794]SUB SHORT[/] {sub_short_open}' if sub_short_open else ''}",
            f"[#738794]NOTIONAL[/] {_money(notional)}  "
            f"[#738794]MARGIN[/] {_money(margin)}  "
            f"[#738794]FREE[/] {_money(free)}",
            f"[#738794]UPNL[/] [{color}]{_money(upnl, True)}[/]  "
            f"[#738794]LONG[/] {_money(broker.get('long_upnl'), True)}  "
            f"[#738794]SHORT[/] {_money(broker.get('short_upnl'), True)}"
            f"{f'  [#738794]SUB NOTIONAL[/] {_money(sub_notional, digits=0)}  [#738794]SUB UPNL[/] {_money(sub_upnl, True)}' if sub_short_open else ''}",
            f"[#738794]CONDITIONAL ORDERS[/] {cond_text}",
            f"[#738794]OPEN SLOTS[/] {_markup(slots) or 'none'}  "
            "[#738794]double-click EXECUTION to flatten all[/]",
        ]
        self._query_text("broker", Text.from_markup("\n".join(lines)))

    def _chart_lines(self, data: dict[str, Any]) -> list[str]:
        candles = data.get("chart") or []
        rows = [row for row in candles if len(row) >= 4]
        if not rows:
            return [_kv("CHART", "waiting for 1H candles")]
        highs = [float(row[1]) for row in rows]
        lows = [float(row[2]) for row in rows]
        closes = [float(row[3]) for row in rows]
        high, low, last = max(highs), min(lows), closes[-1]
        change = (last / closes[0] - 1.0) * 100.0 if closes[0] else 0.0
        change_col = "#5aa9ff" if change >= 0 else "#ef6b6b"
        return [
            _kv("CHART", f"{min(24, len(rows))} × 1H  H {_money(high)}  L {_money(low)}  "
                         f"last [bold #8fd7ff]{_money(last)}[/] [{change_col}]{_pct(change)}[/]"),
            _kv("RANGE", _money(high - low)),
        ]

    def _render_chart(self, data: dict[str, Any]) -> None:
        """Fill the dedicated 1H panel in the consolidated view."""
        candles = [row for row in (data.get("chart") or []) if len(row) >= 4]
        width, panel_height = 48, 10
        for widget_id in ("#chart", "#chart-compact"):
            try:
                panel = self.query_one(widget_id)
                if panel.size.width > 4:
                    width = int(panel.size.width) - 2
                    panel_height = max(4, int(panel.size.height))
                    break
            except Exception:
                continue
        header = self._chart_lines(data)
        if width < 60 and candles:
            # Narrow panel: compact the two header rows into one so the bars
            # keep their rows. The label and candle count stay explicit.
            highs = [float(row[1]) for row in candles]
            lows = [float(row[2]) for row in candles]
            closes = [float(row[3]) for row in candles]
            change = ((closes[-1] / closes[0] - 1.0) * 100.0
                      if closes[0] else 0.0)
            change_col = "#5aa9ff" if change >= 0 else "#ef6b6b"
            header = [f"[#738794]CHART[/] {min(24, len(candles))} × 1H "
                      f"H {_money(max(highs))} L {_money(min(lows))} "
                      f"[{change_col}]{_pct(change)}[/]"]
        # Panel interior = height minus two border rows and the header lines.
        plot_height = max(2, panel_height - 2 - len(header))
        lines = header + _chart_plot(candles, height=plot_height, width=width)
        self._query_text("chart", Text.from_markup("\n".join(lines)))

    def _render_gates(self, data: dict[str, Any]) -> None:
        funnel = data.get("funnel") or {}
        score = sum(bool(funnel.get(k)) for k in ("candle", "sweep", "volume", "m15"))
        steps = " ".join(
            f"{label}{'✓' if funnel.get(key) else '·'}"
            for label, key in (("C", "candle"), ("S", "sweep"), ("V", "volume"), ("15m", "m15"))
        )
        macro = STATUS_BLUE if data.get("macro_pass") else STATUS_RED
        gate = STATUS_BLUE if data.get("entry_gate_ok") else STATUS_RED
        lines = [
            f"[#738794]LIQ[/] {self._liquidation_line(data)}",
            f"[#738794]DEPTH[/] {self._depth_line(data)}",
            f"[#738794]TP ROOM[/] {self._tp_room_line(data)}",
            f"[#738794]BOOK PROFILE[/] {self._book_profile_line(data)},"
            f"[#738794]MACRO[/] [{macro}]{'OPEN' if data.get('macro_pass') else 'FILTERED'}[/]  "
            f"[#738794]ENTRY[/] [{gate}]{'PASS' if data.get('entry_gate_ok') else 'BLOCK'}[/]",
            f"[#738794]FUNNEL[/] {score}/4 {steps}",
            self._long_priority_line(data),
            self._directional_line(data),
            self._vote_gate_line(data),
            self._short_priority_line(data),
            f"[#738794]GATE[/] [#ef6b6b]{_markup(data.get('entry_gate_reason')) or 'all filters pass'}[/]",
            f"[#738794]F&G[/] {self._fear_greed_line(data)}",
        ]
        reasons = list(data.get("macro_reasons") or [])
        if reasons:
            lines.append("[#738794]BLOCK[/] " + " · ".join(
                _markup(reason) for reason in reasons[:2]))
        safeguards = list(data.get("safeguard_reasons") or [])
        if safeguards:
            lines.append("[#738794]SAFE[/] " + " · ".join(
                _markup(reason) for reason in safeguards[:2]))
        invalidation = list(data.get("invalidation_reasons") or [])
        if invalidation:
            lines.append("[#738794]INVALID[/] " + " · ".join(
                _markup(reason) for reason in invalidation[:2]))
        self._query_text("gates", Text.from_markup("\n".join(lines)))

    def _write_slot_row(self, tables: list[DataTable], values: dict[str, Any],
                        slot_no: int, occupied: bool, pnl_pct: float,
                        state: str, pnl_text: str) -> None:
        """Append one ledger row to every visible slot table."""
        for table in tables:
            slots_columns = (SLOT_COLUMNS if table.id == "slot-table"
                             else COMPACT_SLOT_COLUMNS)
            table.add_row(*(_cell(values.get(key, "—"), width, align)
                            for key, width, align in slots_columns),
                          key=str(slot_no))
            try:
                row_key = table.last_row_key
                if occupied:
                    state_width = dict((k, w) for k, w, _ in slots_columns)["STATE"]
                    table.update_cell(row_key, "STATE", Text(
                        _cell(state, state_width, "center"), style="bold #e6edf3"))
                    pnl_width = dict((k, w) for k, w, _ in slots_columns)["PNL"]
                    pnl_style = "#5aa9ff" if pnl_pct >= 0 else "#ef6b6b"
                    table.update_cell(row_key, "PNL", Text(
                        _cell(pnl_text, pnl_width, "right"), style=pnl_style))
            except Exception:
                pass

    def _render_slots(self, data: dict[str, Any]) -> None:
        tables = []
        for widget_id in ("#slot-table", "#slot-table-compact",
                          "#slot-table-detail"):
            try:
                tables.append(self.query_one(widget_id, DataTable))
            except Exception:
                continue
        views = {table.id: _capture_table_view(table) for table in tables}
        for table in tables:
            table.clear()
        for slot in data.get("slots") or []:
            occupied = bool(slot.get("occupied"))
            long_slot = bool(slot.get("long"))
            if occupied:
                state = "OPEN"
                strategy = _plain(slot.get("strategy"))
                pnl = float(slot.get("pnl_pct") or 0.0)
                r_mult = float(slot.get("r_mult") or 0.0)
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
                strategy = "—"
                pnl_text = r_text = age = "—"
                entry = sl = tp1 = tp2 = "—"
                be = "—"
            signal_type = (str(slot.get("entry_type") or "").upper()
                           if occupied else "") or "—"
            # CLASS is the trade side. Leverage and conviction belong to
            # the Governor's entry decision, not the slot row.
            class_name = ("LONG" if long_slot else "SHORT") if occupied else "—"
            equity = float(data.get("equity") or 0.0)
            budget_notional = (equity * float(slot.get("budget_pct") or 0.0)
                               * float(slot.get("max_lev") or 1.0))
            budget_text = f"${budget_notional:,.0f}" if budget_notional else "—"
            lev = float(slot.get("lev") or 0.0)
            if lev <= 0 and occupied:
                lev = (1.0 if int(slot.get("stage") or 2) == 1
                       else float(slot.get("max_lev") or 0.0))
            stage = f"{lev:.1f}x" if occupied and lev > 0 else "—"
            values = {
                "SLOT": f"MAIN-{int(slot.get('slot_no') or 0):02d}",
                "PAIR": _plain(data.get("market")) or "—",
                "CLASS": class_name, "BUDGET": budget_text,
                "LEV G/V/P/E": _slot_vote_text(slot, occupied),
                # Ladder ledger: chunk position within total chunks, and price band range.
                "CHUNKS": _slot_chunks_text(slot),
                "RANGE": (f"{_money(slot.get('ladder_lower_band'))}-"
                          f"{_money(slot.get('ladder_upper_band'))}"
                          if float(slot.get('ladder_lower_band', 0) or 0) > 0
                          and float(slot.get('ladder_upper_band', 0) or 0) > 0
                          else "—"),
                "STATE": state, "STRATEGY": strategy, "SIG": signal_type,
                "SIZE": f"{float(slot.get('size') or 0):.2f}", "ENTRY": entry,
                "NOTIONAL": _slot_notional_text(slot, occupied),
                "PNL": pnl_text, "R": r_text, "SL": sl, "TP1": tp1,
                "TP2": tp2, "AGE": age, "BE": be,
                "T1": "YES" if slot.get("tp1_hit") else "no",
            }
            self._write_slot_row(tables, values,
                                 int(slot.get("slot_no") or 0), occupied,
                                 float(slot.get("pnl_pct") or 0.0),
                                 state, pnl_text)

        # The ledger shows the full book: the compact three-slot MAIN book plus
        # the three shared-margin SUB sleeves (SUB-01..SUB-03) the sniper manages.
        sm = data.get("sub_market") or {}
        auto_snipe = bool(sm.get("auto_snipe"))
        now = time.time()
        for raw_no, slot in sorted((sm.get("slots") or {}).items(),
                                   key=lambda item: int(item[0])):
            if not isinstance(slot, dict):
                continue
            slot_no = int(raw_no)
            status = str(slot.get("status") or "empty").lower()
            occupied = status == "open"
            state = ("OPEN" if occupied else
                     "CLOSING" if status == "closing" else "LIQUID")
            notional = _slot_entry_notional(slot, occupied)
            pnl_usd = float(slot.get("unrealized_pnl") or 0.0)
            pnl_pct = (pnl_usd / notional * 100.0) if notional > 0 else 0.0
            if occupied:
                entry = _money(slot.get("entry_price"))
                sl = _money(slot.get("sl_price"))
                tp1 = _money(slot.get("tp_price"))
                tp2 = _money(slot.get("tp2_price")) if slot.get("tp2_price") else "—"
                lev_text = _sub_slot_leverage_text(slot, True)
                be = "YES" if slot.get("be_active") else "no"
                pnl_text = f"{_pct(pnl_pct)} {_money(pnl_usd, True)}"
                opened = float(slot.get("opened_at") or 0.0)
                age = f"{max(0.0, now - opened) / 60.0:.0f}m" if opened else "—"
            else:
                entry = sl = tp1 = tp2 = lev_text = be = "—"
                pnl_text = age = "—"
            values = {
                "SLOT": _sub_slot_label(slot_no),
                "PAIR": _plain(slot.get("market")) or "—",
                "CLASS": (str(slot.get("side") or "").upper()
                          if occupied else "—") or "—",
                "BUDGET": "shared",
                "LEV G/V/P/E": _slot_vote_text(slot, occupied), "STATE": state,
                "CHUNKS": _slot_chunks_text(slot),
                "RANGE": (f"{_money(slot.get('ladder_lower_band'))}-"
                          f"{_money(slot.get('ladder_upper_band'))}"
                          if float(slot.get('ladder_lower_band', 0) or 0) > 0
                          and float(slot.get('ladder_upper_band', 0) or 0) > 0
                          else "—"),
                "STRATEGY": (_plain(slot.get("strategy")) or "SNIPER") if occupied else "—",
                "SIG": ((_plain(slot.get("entry_type")) or
                         ("AUTO" if auto_snipe else "MANUAL")) if occupied else "—"),
                "SIZE": f"{float(slot.get('size') or 0):.2f}",
                "NOTIONAL": _slot_notional_text(slot, occupied),
                "ENTRY": entry, "PNL": pnl_text, "R": "—", "SL": sl,
                "TP1": tp1, "TP2": tp2, "AGE": age, "BE": be, "T1": "no",
            }
            self._write_slot_row(tables, values, slot_no, occupied,
                                 pnl_pct, state, pnl_text)
        for table in tables:
            _restore_table_view(table, views.get(table.id))

    def _render_params(self, data: dict[str, Any]) -> None:
        "Read-only governor parameter summary (no data changes)."
        gov = data.get("governor") or {}
        levels = gov.get("levels") or {}
        by_cell = _gov_cell_map(data)
        filled = sum(1 for cell in GOV_CELL_ORDER if by_cell.get(cell))
        l1 = levels.get("1") or {}
        tol = _number(gov.get("tol"), 0.0)
        phase, phase_col = _phase_context(data)
        direction = str(gov.get("direction_mode", "short") or "short").lower()
        direction_label = {"short": "Short only", "long": "Long only",
                           "both": "Both"}.get(direction, direction)
        direction_col = {"short": "#ef6b6b", "long": "#54d18c",
                         "both": "#61c7ff"}.get(direction, "#e2b34b")
        ladder_chunks = int(_number(gov.get("ladder_entry_count"), 30))
        ladder_below = _number(gov.get("ladder_lower_band_pct"), 1.0)
        ladder_above = _number(gov.get("ladder_upper_band_pct"), 4.0)
        same_gap = _number(gov.get("entry_same_direction_gap_pct"), 1.5)
        opposite_gap = _number(
            gov.get("entry_opposite_direction_gap_pct"), 1.5)
        sub = data.get("sub_market") or {}
        sub_sl = _number(sub.get("sl_pct"), 2.0)
        sub_tp1 = _number(sub.get("tp_pct"), 2.0)
        sub_tp2 = _number(sub.get("tp2_pct"), 10.0)
        sub_budget = _number(sub.get("budget_pct"), 60.0)
        sub_lev = _number(sub.get("leverage"), 5.0)
        main_slots = data.get("main_slots") or {}
        m1 = main_slots.get("slot_1") or {}
        m2 = main_slots.get("slot_2") or {}
        m1_budget = _number(m1.get("budget_pct"), 10.0)
        m1_lev = _number(m1.get("max_lev"), 3.0)
        m2_budget = _number(m2.get("budget_pct"), 30.0)
        m2_lev = _number(m2.get("max_lev"), 5.0)
        lines = [
            "[bold #8fd7ff]GOVERNOR PARAMETERS[/] (read-only)",
            f"[#738794]POOL[/] cells [{filled}/10]  "
            f"[#738794]phase[/] [{phase_col}]{phase}[/]  "
            f"[#738794]L1[/] {int(_number(l1.get('trades'), 0))}"
            f"@{_number(l1.get('wr')):.0f}%  "
            f"[#738794]tol[/] ±{tol:.1f}",
            f"[#738794]DIRECTION[/] [{direction_col}]{direction_label}[/]  "
            f"[#738794]MAIN min 1x · ORANGE 1-2x · GREEN 1-5x[/]",
            f"[#738794]MAIN+SUB LADDER[/] {ladder_chunks} chunks · short "
            f"-{ladder_below:g}% / +{ladder_above:g}% · long mirrored",
            f"[#738794]ENTRY GAPS[/] same {same_gap:g}% · opposite "
            f"{opposite_gap:g}% · profitable opposite transfers slowly",
            f"[#738794]SUB·SL/TP[/] SL {sub_sl:g}% · TP1 {sub_tp1:g}% · "
            f"TP2 {sub_tp2:g}%  [#738794]BUDGET[/] {sub_budget:g}%  "
            f"[#738794]LEV[/] {sub_lev:g}x",
            f"[#738794]MAIN SLOTS[/] M01 {m1_budget:g}%/{m1_lev:g}x · "
            f"M02 {m2_budget:g}%/{m2_lev:g}x",
            "[#738794]Use PARAMS button to edit thresholds.[/]",
        ]
        try:
            self.query_one("#params-text", Static).update(
                Text.from_markup("\n".join(lines)))
        except Exception:
            pass

    def _render_logs(self, data: dict[str, Any]) -> None:
        """Tail the engine debug log and surface it in the LOGS tab."""
        log_dir = os.getenv("LOG_DIR", str(PROJECT_ROOT / "logs"))
        log_path = Path(log_dir) / "sub_debug.log"
        lines: list[str] = []
        try:
            if log_path.exists():
                with log_path.open("r", encoding="utf-8", errors="replace") as fh:
                    all_lines = fh.read().splitlines()
                lines = all_lines[-40:]
        except OSError:
            lines = ["[#ef6b6b]Unable to read engine log.[/]"]
        if not lines:
            lines = ["[#738794](no log lines yet)[/]"]
        try:
            self.query_one("#logs-text", Static).update(
                Text.from_markup("\n".join(lines)))
        except Exception:
            pass

    def _render_watch_zones(self, data: dict[str, Any]) -> None:
        "Read-only price-reaction watch zones (no data changes)."
        pr = data.get("price_reaction") or {}
        if not pr or not pr.get("enabled"):
            text = Text.from_markup(
                "[#738794]PRICE REACTION WATCH ZONES[/]\n"
                "[#888888]tracker disabled[/]")
        else:
            price = float(data.get("price") or 0.0)
            zone = float(pr.get("zone_center") or 0.0)
            bias = str(pr.get("bias") or "NEUTRAL")
            approach = str(pr.get("approach_dir") or "FLAT")
            in_zone = bool(pr.get("in_zone"))
            confirm = float(pr.get("confirmation_score") or 0.0)
            size_mult = float(pr.get("size_multiplier") or 1.0)
            reversal = float(pr.get("reversal_rate") or 0.0)
            touches = int(pr.get("touches") or 0)
            live_zones = int(pr.get("live_zone_count", 0) or 0)
            breakout = bool(pr.get("breakout_risk", False))
            bias_col = ("#54d18c" if bias == "SUPPORT"
                        else "#ef6b6b" if bias == "RESISTANCE" else "#e2b34b")
            zone_state = "[#54d18c]IN ZONE[/]" if in_zone else "[#888888]outside[/]"
            lines = [
                "[bold #8fd7ff]PRICE REACTION WATCH ZONES[/] (read-only)",
                f"[#738794]PRICE[/] {price:.4f}  {zone_state}  "
                f"[#738794]ZONES[/] {live_zones} live",
                f"[{bias_col}]ZONE {bias}[/] {zone:.4f}",
                f"[#738794]APPROACH {approach}[/]  "
                f"[#738794]CONF {confirm:.2f}  SIZE x{size_mult:.2f}[/]",
                f"[#738794]REVERSAL {reversal*100:.0f}%  TOUCHES {touches}[/]  "
                f"[#738794]{'BREAKOUT RISK' if breakout else 'no breakout'}[/]",
            ]
            if price > 0 and zone > 0:
                dist_pct = (price - zone) / zone * 100.0
                lines.append(f"[#738794]DIST[/] {dist_pct:+.2f}% from zone")
                try:
                    prox_val = float(pr.get("proximity_pct"))
                except (TypeError, ValueError):
                    prox_val = -100.0
                if prox_val > -100.0:
                    lines.append(
                        f"[#738794]PROX[/] [{bias_col}]{prox_val:.0f}%[/] readiness")
            text = Text.from_markup("\n".join(lines))
        try:
            self.query_one("#watch-text", Static).update(text)
        except Exception:
            pass

    def _render_book_depth(self, data: dict[str, Any]) -> None:
        """Center the BTC book-depth ladder."""
        rows = 27
        try:
            widget = self.query_one("#book-depth-btc-text", Static)
            measured = int(getattr(widget.size, "height", 0) or 0)
            if measured > 0:
                rows = max(8, measured)
        except Exception:
            pass
        btc_text = Text.from_markup("\n".join(_book_depth_lines(data, "BTC", rows)))
        try:
            self.query_one("#book-depth-btc-text", Static).update(btc_text)
        except Exception:
            pass

    def _render_price_reaction(self, data: dict[str, Any]) -> None:
        """Show current price vs the nearest price-reaction zone level.

        Independent panel (own row/widget) -- price reaction is a separate
        confirmation/sizing layer, not part of phase/traffic.
        """
        pr = data.get("price_reaction") or {}
        if not pr or not pr.get("enabled"):
            self._query_text("price-reaction-text", Text.from_markup(
                "[#738794]PRICE REACTION[/]\n[#888888]tracker disabled[/]"))
            return
        price = float(data.get("price") or 0.0)
        zone = float(pr.get("zone_center") or 0.0)
        bias = str(pr.get("bias") or "NEUTRAL")
        approach = str(pr.get("approach_dir") or "FLAT")
        in_zone = bool(pr.get("in_zone"))
        confirm = float(pr.get("confirmation_score") or 0.0)
        rev_conf = float(pr.get("reversal_confidence", confirm) or confirm)
        reversal = float(pr.get("reversal_rate") or 0.0)
        touches = int(pr.get("touches") or 0)
        size_mult = float(pr.get("size_multiplier") or 1.0)
        # delta / volume / TPO aggregates
        avg_vol = float(pr.get("avg_volume_ratio", 0.0) or 0.0)
        avg_spd = float(pr.get("avg_approach_speed", 0.0) or 0.0)
        sweep_rate = float(pr.get("sweep_rate", 0.0) or 0.0)
        breakout = bool(pr.get("breakout_risk", False))
        tpo_count = int(pr.get("tpo_count", 0) or 0)
        tpo_density = float(pr.get("tpo_density", 0.0) or 0.0)
        tpo_accepted = bool(pr.get("tpo_accepted", False))
        source = str(pr.get("source") or "LEARNED")
        live_score = float(pr.get("live_score", 0.0) or 0.0)
        delta_balance = float(pr.get("delta_balance", 0.0) or 0.0)
        live_zones = int(pr.get("live_zone_count", 0) or 0)
        try:
            prox_pct = float(pr.get("proximity_pct"))
        except (TypeError, ValueError):
            prox_pct = -100.0
        source_tag = str(pr.get("source") or "").upper()
        if (prox_pct <= -100.0 and price > 0 and zone > 0
                and source_tag != "NONE"):
            lo = float(pr.get("zone_lo") or 0.0)
            hi = float(pr.get("zone_hi") or 0.0)
            if lo > 0 and hi > 0:
                edge = price if lo <= price <= hi else (lo if price < lo else hi)
            else:
                edge = zone
            band_dist_pct = abs(price - edge) / price * 100.0
            prox_pct = max(0.0, min(
                99.0, (1.0 - band_dist_pct / 2.5) * 99.0))
        prox_text = ("—" if prox_pct <= -100.0
                     else f"{prox_pct:.0f}%")

        bias_col = "#54d18c" if bias == "SUPPORT" else "#ef6b6b" if bias == "RESISTANCE" else "#e2b34b"
        zone_state = "[#54d18c]IN ZONE[/]" if in_zone else "[#888888]outside[/]"
        appr_col = "#54d18c" if approach == "UP" else "#ef6b6b" if approach == "DOWN" else "#e2b34b"
        br_col = "#ef6b6b" if breakout else "#54d18c"

        if price > 0 and zone > 0:
            dist_pct = (price - zone) / zone * 100.0
            dist_str = f"{dist_pct:+.2f}%"
            dist_col = "#ef6b6b" if abs(dist_pct) < 0.1 else "#54d18c"
        else:
            dist_str = "n/a"
            dist_col = "#888888"

        lines = [
            f"[bold #8fd7ff]PRICE[/] {price:.4f}  {zone_state}  "
            f"[#738794]SRC[/] {source} ({live_zones} live)",
            f"[{bias_col}]ZONE {bias}[/] {zone:.4f}",
            f"[{appr_col}]APPROACH {approach}[/]  [{dist_col}]{dist_str}[/]  "
            f"[#738794]PROX[/] {prox_text}",
            f"[#738794]REVERSAL {reversal*100:.0f}% TOUCH {touches}[/]",
            f"[#738794]CONF {confirm:.2f}  REV_CONF {rev_conf:.2f}  SIZE x{size_mult:.2f}[/]",
            f"[#738794]VOL {avg_vol:.1f}x  DELTA {delta_balance:+.2f}  "
            f"LIVE Q {live_score:.2f}[/]",
            f"[#738794]SPD {avg_spd:.1f}xATR  SWEEP {sweep_rate*100:.0f}%[/]",
            f"[{br_col}]BREAKOUT {'RISK' if breakout else 'clean'}[/]  "
            f"[#738794]TPO {tpo_count}h x{tpo_density:.1f} {'ACC' if tpo_accepted else ''}[/]",
        ]

        next_center = pr.get("next_lower_center")
        if next_center is not None:
            try:
                next_center = float(next_center)
                next_dist = pr.get("next_lower_distance_pct")
                if next_dist is None and price > 0:
                    next_dist = (next_center - price) / price * 100.0
                next_dist = float(next_dist or 0.0)
                reach = pr.get("next_lower_reach_probability")
                attempts = int(pr.get("next_lower_reach_attempts") or 0)
                reached = int(pr.get("next_lower_reached") or 0)
                if reach is None:
                    reach_text = "[#e2b34b]n/a[/]"
                else:
                    reach_text = f"{float(reach) * 100:.0f}%"
                    if attempts:
                        reach_text += f" ({reached}/{attempts})"
                horizon = int(pr.get("next_lower_reach_horizon_bars") or 0)
                horizon_text = f" {horizon / 60:.0f}h" if horizon else ""
                next_rev = pr.get("next_lower_reversal_rate")
                next_meta = ""
                if next_rev is not None:
                    next_meta = (f"  [#738794]REV {float(next_rev) * 100:.0f}%"
                                 f" TOUCH {int(pr.get('next_lower_touches') or 0)}[/]")
                next_col = "#ef6b6b" if (reach is not None and float(reach) >= 0.5) else "#54d18c"
                lines.extend([
                    f"[#738794]NEXT LOW[/] {next_center:.4f}  [{next_col}]{next_dist:+.2f}%[/]",
                    f"[#738794]REACH{horizon_text}[/] [{next_col}]{reach_text}[/]{next_meta}",
                ])
            except (TypeError, ValueError):
                pass

        if bool(pr.get("bottom_candidate")):
            bottom_conf = float(pr.get("bottom_confidence") or 0.0)
            lines.append(
                f"[#54d18c]BOTTOM CANDIDATE[/] [#738794]CONF[/] {bottom_conf * 100:.0f}%")
        else:
            lines.append("[#738794]BOTTOM[/] [#888888]no support reaction[/]")


        # Learned vs current-data comparison: current data is source of truth.
        confirms = bool(pr.get("current_confirms_learned"))
        conf_col = "#54d18c" if confirms else "#ef6b6b"
        live_bias = str(pr.get("live_zone_bias") or "NEUTRAL")
        learned_bias = str(pr.get("learned_zone_bias") or "NEUTRAL")
        lines.append(
            f"[#738794]LIVE vs LEARNED[/] [{conf_col}]"
            f"{'CONFIRMS' if confirms else 'DIFFERS'}[/] "
            f"live {live_bias[:4]} / learned {learned_bias[:4]}")

        self._query_text("price-reaction-text", Text.from_markup("\n".join(lines)))

    def _render_phase(self, data: dict[str, Any]) -> None:
        """Current trading phase derived from all gates and filters.

        Mirrors the engine ticker verdict so the board shows the same final
        decision for the trained main market, plus a separate phase read for
        the currently picked/open sub-market sleeve.
        """
        main_confirm = data.get("phase_confirmation") or {}
        main_phase, macro_color, macro_detail = _main_macro_panel_phase(data)
        sm = data.get("sub_market") or {}
        main_market = str(sm.get("main_market") or data.get("market") or "—")
        main_score = float(sm.get("main_score", 0.0) or 0.0)
        main_line = (f"[#738794]MAIN[/] {main_market}  "
                     f"[#738794]MACRO[/] {main_phase}  "
                     f"[#738794]SCAN SCORE[/] {main_score:.0f}")
        main_light = str(main_confirm.get("light") or "RED")
        main_permission = bool(main_confirm.get(
            "permission_allowed", main_confirm.get("entry_allowed", False)))
        main_action, main_action_col = _phase_light_status(
            bool(main_confirm.get("entry_allowed", False)),
            bool(main_confirm.get("scale_allowed", False)),
            main_permission)
        main_reason = _markup(main_confirm.get("reason") or "")
        main_kdj = _phase_kdj_line(main_confirm)
        main_traffic = (
            f"[#738794]TRAFFIC[/] {_phase_light_line(main_light)}  "
            f"[{main_action_col}]{main_action}[/]")
        # Dedicated 15m ATR SPIKE monitor line (direction + magnitude + slope)
        atr_state = str(main_confirm.get("atr_state") or "NO_DATA").strip().upper()
        main_spike = ""
        if atr_state != "NO_DATA":
            atr_direction = str(main_confirm.get("atr_direction") or "neutral").strip().lower()
            atr_spike = bool(main_confirm.get("atr_spike", False))
            try:
                slope = float(main_confirm.get("atr_slope_pct") or 0.0)
            except (TypeError, ValueError):
                slope = 0.0
            try:
                mag = float(main_confirm.get("atr_magnitude") or 0.0)
            except (TypeError, ValueError):
                mag = 0.0
            if atr_spike and atr_direction == "long":
                main_spike = (f"[#738794]SPIKE[/] [#58d68d]\u25b2 UP {mag:.2f}x[/] "
                              f"[#738794]slope {slope:+.2f}%[/]")
            elif atr_spike and atr_direction == "short":
                main_spike = (f"[#738794]SPIKE[/] [#ef6b6b]\u25bc DOWN {mag:.2f}x[/] "
                              f"[#738794]slope {slope:+.2f}%[/]")
            else:
                main_spike = (f"[#738794]SPIKE[/] [white]\u2500 neutral {mag:.2f}x[/] "
                              f"[#738794]slope {slope:+.2f}%[/]")
        main_line += f"\n{main_traffic}"
        if main_spike:
            main_line += f"\n{main_spike}"
        if main_kdj:
            main_line += f"\n{main_kdj}"
        if main_reason:
            main_line += f"\n[#738794]{main_reason}[/]"
        setup = data.get("account_setup") or {}
        setup_line = ""
        if setup:
            setup_state = str(setup.get("state") or "BLOCKED")
            setup_col = (STATUS_RED if setup_state == "BLOCKED"
                         else STATUS_WHITE)
            setup_line = (
                f"\n[#738794]ACCOUNT[/] HEDGE · "
                f"{float(setup.get('leverage', 5) or 5):.0f}x · ISOLATED · "
                f"[{setup_col}]{setup_state}[/]")
        self._query_text("phase-text", Text.from_markup(
            f"[bold {macro_color}]{main_phase}[/]\n"
            f"[#738794]{macro_detail}[/]\n{main_line}{setup_line}"))

        view, view_index, view_count = _rotating_phase_view(sm)
        view_label = ""
        info: dict[str, Any] = {}
        if view is not None:
            view_label = str(view.get("label") or view.get("type") or "SUB")
            picked = str(view.get("market") or "")
            sub_phase = str(view.get("phase") or "NEUTRAL")
            sub_score = float(view.get("score", 0.0) or 0.0)
            picked_light = str(view.get("light") or "RED")
            entry_allowed = bool(view.get("entry_allowed", False))
            scale_allowed = bool(view.get("scale_allowed", False))
            permission_allowed = bool(view.get(
                "permission_allowed", entry_allowed))
            sub_reason = _markup(view.get("reason") or "")
            sub_kdj = _phase_kdj_line(view)
            info = view
            signal = str(view.get("strategy") or "WAIT")[:18]
            sub_id = str(view.get("slot_id") or "—")
            roll_id = (str(sm.get("active_roll_id") or "—")
                       if view.get("active") else "—")
            exh = float(view.get("exhaustion", 0.0) or 0.0)
            exhausted = bool(view.get("exhausted", False))
            exh_reasons = ", ".join(
                str(item) for item in (view.get("exhaust_reasons") or []))
        else:
            picked = str(sm.get("picked_market") or "")
            sub_phase = str(sm.get("picked_phase") or "NEUTRAL")
            sub_score = float(sm.get("picked_score", 0.0) or 0.0)
            picked_light = str(sm.get("picked_light") or "RED")
            entry_allowed = bool(sm.get("picked_entry_allowed", False))
            scale_allowed = bool(sm.get("picked_scale_allowed", False))
            permission_allowed = bool(sm.get(
                "picked_permission_allowed", entry_allowed))
            sub_reason = _markup(sm.get("picked_light_reason") or "")
            sub_kdj = _phase_kdj_line(sm, prefix="picked_kdj_")
            if picked:
                info = ((sm.get("scan") or {}).get(picked) or {})
                info = info if isinstance(info, dict) else {}
            signal = str(sm.get("picked_strategy") or "WAIT")[:18]
            sub_id = str(sm.get("active_sub_id") or sm.get("picked_sub_id") or "—")
            roll_id = str(sm.get("active_roll_id") or "—")
            exh = float(sm.get("picked_exhaustion", 0.0) or 0.0)
            exhausted = bool(sm.get("picked_exhausted"))
            exh_reasons = ", ".join(
                str(item) for item in (sm.get("picked_exhaust_reasons") or []))
        sub_direction, sub_side = _sub_direction_summary(sm, view)
        sub_color = {"BEAR": STATUS_BLUE, "WEAK BEAR": STATUS_WHITE,
                     "BULL": STATUS_RED}.get(sub_phase, STATUS_WHITE)
        sub_action, sub_action_col = _phase_light_status(
            entry_allowed, scale_allowed, permission_allowed)
        sub_light_line = (f"[#738794]TRAFFIC[/] "
                          f"{_phase_light_line(picked_light)}  "
                          f"[{sub_action_col}]{sub_action}[/]")
        view_prefix = (
            f"[#738794]VIEW[/] {view_index + 1}/{view_count}  "
            f"[bold]{_markup(view_label)}[/]\n" if view is not None else "")
        if not picked:
            empty_line = ("[#738794]No scanned market in this SUB view.[/]\n"
                          if view is not None else
                          "[#738794]No sub-market picked yet.[/]\n")
            _atr_src_wait = view if view is not None else sm
            if not isinstance(_atr_src_wait, dict):
                _atr_src_wait = sm

            def _wait_atr(key: str):
                value = _atr_src_wait.get(key)
                return sm.get(key) if value is None else value

            sub_atr_state_wait = str(
                _wait_atr("atr_state") or "NO_DATA").strip().upper()
            sub_atr_line_wait = (
                "\n[#738794]SPIKE[/] [white]\u2500 no data[/]")
            if sub_atr_state_wait != "NO_DATA":
                sub_atr_direction_wait = str(_wait_atr("atr_direction") or "neutral").strip().lower()
                sub_atr_spike_wait = bool(_wait_atr("atr_spike") or False)
                sub_atr_mag_wait = _wait_atr("atr_magnitude")
                sub_atr_pct_wait = _wait_atr("atr_atr_pct")
                sub_atr_slope_wait = _wait_atr("atr_slope_pct")
                sub_atr_stiff_wait = bool(_wait_atr("atr_slope_stiff") or False)
                try:
                    sub_mag_wait = float(sub_atr_mag_wait)
                except (TypeError, ValueError):
                    sub_mag_wait = 0.0
                try:
                    sub_pct_wait = float(sub_atr_pct_wait)
                except (TypeError, ValueError):
                    sub_pct_wait = 0.0
                try:
                    sub_slope_wait = float(sub_atr_slope_wait)
                except (TypeError, ValueError):
                    sub_slope_wait = 0.0
                sub_stiff_wait = "stiff" if sub_atr_stiff_wait else "flat"
                if sub_atr_spike_wait:
                    sub_arrow_wait = "\u25b2" if sub_atr_direction_wait == "long" else "\u25bc"
                    sub_atr_col_wait = STATUS_GREEN if sub_atr_direction_wait == "long" else STATUS_RED
                    verdict_wait = "UP" if sub_atr_direction_wait == "long" else "DOWN"
                    sub_atr_line_wait = (f"\n[#738794]SPIKE[/] [{sub_atr_col_wait}]{sub_arrow_wait} {verdict_wait} "
                                         f"{sub_mag_wait:.2f}x[/] [#738794]slope {sub_slope_wait:+.2f}%[/]")
                else:
                    sub_atr_line_wait = (f"\n[#738794]SPIKE[/] [white]\u2500 neutral {sub_mag_wait:.2f}x[/] "
                                         f"[#738794]slope {sub_slope_wait:+.2f}%[/]")

            sub_text = (f"{view_prefix}[bold {STATUS_WHITE}]WAITING[/]\n"
                        f"{empty_line}"
                        f"[#738794]AUTO-SNIPE DIRECTION[/] {sub_direction} · "
                        f"[#738794]SIDE[/] {sub_side}\n"
                        f"{sub_light_line}\n{sub_kdj}{sub_atr_line_wait}")
        else:
            rsi = float(info.get("rsi", 0.0) or 0.0)
            st = int(float(info.get("supertrend", 0) or 0))
            adx = float(info.get("adx", 0.0) or 0.0)
            drop = float(info.get("drop_pct", 0.0) or 0.0)
            snipe = "AUTO" if sm.get("auto_snipe") else "MANUAL"
            if view is None:
                exh = float(sm.get(
                    "picked_exhaustion", info.get("exhaustion", 0.0)) or 0.0)
                exhausted = bool(sm.get("picked_exhausted")
                                 or info.get("exhausted"))
            exh_col = STATUS_RED if exhausted else STATUS_WHITE
            used_margin = float(sm.get("margin_used", 0.0) or 0.0)
            margin_budget = float(sm.get("margin_budget", 0.0) or 0.0)
            # Sub market ATR spike info (15m)
            sub_atr_state = str(view.get("atr_state") or sm.get("atr_state") or "NO_DATA").strip().upper()
            sub_atr_line = "\n[#738794]SPIKE[/] [white]\u2500 no data[/]"
            if sub_atr_state != "NO_DATA":
                sub_atr_direction = str(view.get("atr_direction") or sm.get("atr_direction") or "neutral").strip().lower()
                sub_atr_spike = bool(view.get("atr_spike") or sm.get("atr_spike", False))
                sub_atr_magnitude = view.get("atr_magnitude") or sm.get("atr_magnitude")
                sub_atr_pct = view.get("atr_atr_pct") or sm.get("atr_atr_pct")
                sub_atr_slope = view.get("atr_slope_pct") or sm.get("atr_slope_pct")
                sub_atr_stiff = bool(view.get("atr_slope_stiff") or sm.get("atr_slope_stiff", False))
                try:
                    sub_mag = float(sub_atr_magnitude)
                except (TypeError, ValueError):
                    sub_mag = 0.0
                try:
                    sub_pct = float(sub_atr_pct)
                except (TypeError, ValueError):
                    sub_pct = 0.0
                try:
                    sub_slope = float(sub_atr_slope)
                except (TypeError, ValueError):
                    sub_slope = 0.0
                sub_stiff = "stiff" if sub_atr_stiff else "flat"
                if sub_atr_spike:
                    sub_arrow = "\u25b2" if sub_atr_direction == "long" else "\u25bc"
                    sub_atr_col = STATUS_GREEN if sub_atr_direction == "long" else STATUS_RED
                    verdict = "UP" if sub_atr_direction == "long" else "DOWN"
                    sub_atr_line = (f"\n[#738794]SPIKE[/] [{sub_atr_col}]{sub_arrow} {verdict} "
                                    f"{sub_mag:.2f}x[/] [#738794]slope {sub_slope:+.2f}%[/]")
                else:
                    sub_atr_line = (f"\n[#738794]SPIKE[/] [white]\u2500 neutral {sub_mag:.2f}x[/] "
                                    f"[#738794]slope {sub_slope:+.2f}%[/]")

            sub_text = (
                f"{view_prefix}[bold {sub_color}]{sub_phase}[/]  "
                f"[#738794]score[/] {sub_score:.1f}\n"
                f"{sub_light_line}\n"
                f"{sub_kdj}{sub_atr_line}\n"
                f"[#738794]SLOT[/] {sub_id} {roll_id}  "
                f"[#738794]PICKED[/] {_markup(picked)}\n"
                f"[#738794]EXH[/] [{exh_col}]{exh:.0f}"
                f"{' ⚠' if exhausted else ''}[/]"
                f"{(' ' + _markup(exh_reasons)) if exh_reasons else ''}\n"
                f"[#738794]RSI[/] {rsi:.0f}  "
                f"[#738794]ST[/] {st:+d}  "
                f"[#738794]ADX[/] {adx:.0f}  "
                f"[#738794]10b[/] {drop:+.1f}%\n"
                f"[#738794]BUDGET[/] ${used_margin:,.0f} / ${margin_budget:,.0f}"
                f" ({float(sm.get('budget_pct', 0)):.0f}%)  "
                f"[#738794]SLOT CAP[/] {float(sm.get('slot_margin_pct', 0)):.0f}%\n"
                f"[#738794]MODE[/] {snipe}  "
                f"[#738794]MIN[/] {float(sm.get('min_score', 0.0) or 0):.0f}  "
                f"[#738794]DIR[/] {sub_direction}  "
                f"[#738794]SIDE[/] {sub_side}  "
                f"[#738794]SIG[/] {signal}"
            )
            train_line = _sub_training_line(sm)
            if train_line:
                sub_text += "\n" + train_line
        if sub_reason:
            sub_text += f"\n[#738794]{sub_reason}[/]"
        self._query_text("phase-sub-text", Text.from_markup(sub_text))

    def _render_governor(self, data: dict[str, Any]) -> None:
        """Read-only summary of the pooled signal-type cells.

        Mirrors the consolidated Governor block but expands all ten buckets
        (LONG/SHORT x BOUNCE/BREAKOUT/RETEST/FAKEOUT/SWEEP) with sample count,
        WR, average R and the cell's ATR/RSI/Supertrend/volume signature.
        """
        try:
            widget = self.query_one("#governor-compact-text", Static)
        except Exception:
            return
        gov = data.get("governor") or {}
        by_cell = _gov_cell_map(data)
        filled = sum(1 for cell in GOV_CELL_ORDER if by_cell.get(cell))
        levels = gov.get("levels") or {}
        l1 = levels.get("1") or {}
        phase, phase_col = _phase_context(data)
        tol = _number(gov.get("tol"), 0.0)
        lines = [
            f"[#738794]POOL[/] side|entry_type · all TF  "
            f"[#738794]cells[/] [{STATUS_BLUE if filled else STATUS_WHITE}]{filled}/10[/]"
            f"[#738794]  phase[/] [{phase_col}]{phase}[/]"
            f"[#738794]  L1[/] {int(_number(l1.get('trades'), 0))}"
            f"@{_number(l1.get('wr')):.0f}%"
            f"[#738794]  tol[/] ±{tol:.1f}",
            _gov_entry_header(),
        ]
        for entry in GOV_ENTRY_TYPES:
            lines.append(_gov_entry_row(entry, by_cell, levels, tol))
        if not by_cell:
            lines.append("[#738794]warming up — shadow trades build the pooled cells[/]")
        widget.update(Text.from_markup("\n".join(lines)))

    def _directional_line(self, data: dict[str, Any]) -> str:
        """Show the 3-way directional regime and the votes behind it."""
        regime = data.get("directional") or {}
        state = str(regime.get("state") or "neutral")
        lv = [str(x) for x in (regime.get("long_votes") or [])]
        sv = [str(x) for x in (regime.get("short_votes") or [])]
        net = float(regime.get("net") or 0)
        lw = float(regime.get("long_weight") or 0)
        sw = float(regime.get("short_weight") or 0)
        if state == "short":
            label, color = "SHORT ALLOWED", STATUS_BLUE
        elif state == "long":
            label, color = "PRIORITY LONG (short=1x probe, 4/4)", STATUS_BLUE
        else:
            label, color = "NEUTRAL — REST/BLOCK", STATUS_WHITE
        lsh = float(regime.get("long_share") or 0)
        ssh = float(regime.get("short_share") or 0)
        nsh = float(regime.get("neutral_share") or 0)
        return (f"[#738794]REGIME[/] [{color}]{label}[/] "
                f"[{STATUS_BLUE}]L {lsh:.0f}%[/] "
                f"[{STATUS_WHITE}]N {nsh:.0f}%[/] "
                f"[{STATUS_RED}]S {ssh:.0f}%[/] "
                f"[#738794]L:{','.join(lv) or '-'} S:{','.join(sv) or '-'}[/]")

    def _short_priority_line(self, data: dict[str, Any]) -> str:
        """Show which filters currently boost short conviction/size."""
        sp = data.get("short_priority") or {}
        aligned = [str(x) for x in (sp.get("aligned") or [])]
        pts = float(sp.get("points") or 0.0)
        mult = float(sp.get("size_mult") or 1.0)
        if not aligned:
            return "[#738794]SHORT BOOST[/] —"
        return (f"[#738794]SHORT BOOST[/] [{STATUS_BLUE}]+{pts:.0f} pts[/] "
                f"[#738794]x{mult:.2f} size[/] "
                f"[#8fd7ff]{', '.join(aligned)}[/]")

    def _vote_gate_line(self, data: dict[str, Any]) -> str:
        """Show the VWAP-edge + liquidity execute gate and vote leverage."""
        gate = data.get("entry_gate") or {}
        if not gate.get("enabled", False):
            return "[#738794]VOTE GATE[/] disabled"
        long_g = gate.get("long") or {}
        short_g = gate.get("short") or {}
        side = str(gate.get("vwap_side") or "?")
        hollow = str(gate.get("hollow_side") or "")
        ll = float(gate.get("vote_leverage_long") or 0.0)
        sl = float(gate.get("vote_leverage_short") or 0.0)
        def part(name: str, g: dict[str, Any], vote_lev: float) -> str:
            if g.get("allowed"):
                mode = str(g.get("mode") or "normal")
                lev = float(g.get("leverage") or vote_lev or 0.0)
                tag = "probe" if mode == "probe" else "GO"
                return f"[{STATUS_BLUE}]{name} {tag} {lev:.1f}x[/]"
            return f"[{STATUS_RED}]{name} BLOCK[/]"
        hollow_txt = f" hollow:{hollow}" if hollow else ""
        return (f"[#738794]VOTE GATE[/] price:{side}{hollow_txt}  "
                f"{part('LONG', long_g, ll)}  "
                f"{part('SHORT', short_g, sl)}")

    def _long_priority_line(self, data: dict[str, Any]) -> str:
        """Show which filters currently boost long conviction/size."""
        lp = data.get("long_priority") or {}
        aligned = [str(x) for x in (lp.get("aligned") or [])]
        pts = float(lp.get("points") or 0.0)
        mult = float(lp.get("size_mult") or 1.0)
        if not aligned:
            return "[#738794]LONG BOOST[/] —"
        return (f"[#738794]LONG BOOST[/] [{STATUS_BLUE}]+{pts:.0f} pts[/] "
                f"[#738794]x{mult:.2f} size[/] "
                f"[#8fd7ff]{', '.join(aligned)}[/]")

    def _render_gate_strip(self, data: dict[str, Any]) -> None:
        """Update the dot strip under the title with each gate's live state."""
        try:
            strip = self.query_one("#gate-strip", GateStrip)
        except Exception:
            return

        G, R, W = STATUS_BLUE, STATUS_RED, STATUS_WHITE
        items: list[tuple[str, str, str]] = []

        # MACRO regime
        items.append(("MACRO", G if data.get("macro_pass") else R, ""))
        # Supertrend 4H/12H direction: bullish=blue, bearish=red, warmup=white
        st = int(data.get("supertrend_4h") or 0)
        if st == 1:
            items.append(("ST", G, "bull"))
        elif st == -1:
            items.append(("ST", R, "bear"))
        else:
            items.append(("ST", W, ""))

        # ENTRY gate (price vs VWAP band)
        items.append(("ENTRY", G if data.get("entry_gate_ok") else R, ""))

        # FUNNEL score x/4
        funnel = data.get("funnel") or {}
        score = sum(bool(funnel.get(k)) for k in ("candle", "sweep", "volume", "m15"))
        items.append(("FNL", G if score >= 4 else R if score == 0 else W, f"{score}/4"))

        # CONSOLIDATION filter: red when ranging (no clear trend), green trending.
        mstate = int(data.get("market_state") or 0)
        adx_1h = float(data.get("adx_1h") or 0)
        if mstate == 2:
            items.append(("CONSOL", R, f"ADX{adx_1h:.0f}"))
        else:
            items.append(("CONSOL", G, f"ADX{adx_1h:.0f}"))

        # ATR SPIKE (15m): always-visible direction + magnitude monitor
        pc = data.get("phase_confirmation") or {}
        atr_state = str(pc.get("atr_state") or "NO_DATA").strip().upper()
        if atr_state == "NO_DATA":
            items.append(("SPIKE", W, "no data"))
        else:
            atr_dir = str(pc.get("atr_direction") or "neutral").strip().lower()
            atr_spiked = bool(pc.get("atr_spike", False))
            try:
                atr_mag = float(pc.get("atr_magnitude") or 0.0)
            except (TypeError, ValueError):
                atr_mag = 0.0
            if atr_spiked and atr_dir == "long":
                items.append(("SPIKE\u2191", G, f"UP {atr_mag:.1f}x"))
            elif atr_spiked and atr_dir == "short":
                items.append(("SPIKE\u2193", R, f"DOWN {atr_mag:.1f}x"))
            else:
                items.append(("SPIKE", W, f"{atr_mag:.1f}x"))

        # RSI regime
        rsi = float(data.get("rsi_1h") or 0)
        items.append(("RSI", G if 30 < rsi < 70 else R, f"{rsi:.0f}"))

        # FEAR & GREED
        fg = data.get("fear_greed") or {}
        fg_val = fg.get("value")
        if fg_val is None:
            items.append(("FNG", W, ""))
        else:
            fg_val = int(fg_val)
            items.append(("FNG", G if 25 <= fg_val < 75 else R, str(fg_val)))

        # PRICE REACTION: learned zone proximity, always visible.
        pr = data.get("price_reaction") or {}
        if not pr.get("enabled"):
            items.append(("⚡PR", W, ""))
        else:
            pr_bias = str(pr.get("bias") or "NEUTRAL")
            pr_zone = float(pr.get("zone_center") or 0.0)
            pr_in = bool(pr.get("in_zone"))
            pr_conf = float(pr.get("confirmation_score") or 0.0)
            pr_price = float(data.get("price") or 0.0)
            pr_dist = ((pr_price - pr_zone) / pr_zone * 100.0
                       if (pr_price > 0 and pr_zone > 0) else 0.0)
            pr_col = G if pr_in else W
            pr_short = pr_bias[:4]
            pr_value = f"{pr_short} {pr_zone:.2f} {pr_dist:+.1f}% c{pr_conf:.2f}"
            pr_next = pr.get("next_lower_center")
            if pr_next is not None:
                pr_reach = pr.get("next_lower_reach_probability")
                pr_reach_text = (f"{float(pr_reach) * 100:.0f}%"
                                 if pr_reach is not None else "n/a")
                pr_value += f" ↓{float(pr_next):.2f} R{pr_reach_text}"
            items.append(("⚡PR", pr_col, pr_value))

        # Directional regime: 3-way state + the L/N/S score shares on the dot.
        regime = data.get("directional") or {}
        state = str(regime.get("state") or "neutral")
        lsh = float(regime.get("long_share") or 0)
        nsh = float(regime.get("neutral_share") or 0)
        ssh = float(regime.get("short_share") or 0)
        score = f"L{lsh:.0f}/N{nsh:.0f}/S{ssh:.0f}"
        if state == "short":
            items.append(("REGIME", G, f"SHORT {score}"))
        elif state == "long":
            items.append(("REGIME", G, f"LONG/probe {score}"))
        else:
            items.append(("REGIME", W, f"REST {score}"))

        # DEPTH guard (long side)
        depth = data.get("depth") or {}
        if not depth.get("enabled"):
            items.append(("DEP", W, ""))
        elif float(depth.get("updated") or 0) <= 0:
            items.append(("DEP", W, ""))
        else:
            lg = depth.get("long_guard") or {}
            ok = lg.get("ok", True)
            thin = bool(depth.get("thin_side"))
            vac = bool(depth.get("vacuum_side"))
            items.append(("DEP", G if ok and not thin and not vac else R, ""))

        # TP ROOM
        room = (depth.get("tp_room") or {})
        items.append(("TP", G if room.get("enabled") else W, ""))

        # SOL book bias (own order book imbalance)
        sol_imb = float(depth.get("imbalance") or 0.0)
        if not depth.get("enabled") or float(depth.get("updated") or 0) <= 0:
            items.append(("SOL", W, ""))
        elif sol_imb >= 0.20:
            items.append(("SOL", G, "bid"))
        elif sol_imb <= -0.20:
            items.append(("SOL", R, "ask"))
        else:
            items.append(("SOL", W, ""))

        # BTC lead
        btc_side = str(depth.get("btc_bias_side") or "")
        if float(depth.get("btc_last_update") or 0) <= 0:
            items.append(("BTC", W, ""))
        elif btc_side == "long":
            items.append(("BTC", G, "bid"))
        elif btc_side == "short":
            items.append(("BTC", R, "ask"))
        else:
            items.append(("BTC", W, ""))

        # Priority boosts: how many filters read against the other side
        lp = data.get("long_priority") or {}
        lpts = float(lp.get("points") or 0.0)
        items.append(("LONG↑", G if lpts > 0 else W, f"+{lpts:.0f}" if lpts > 0 else ""))
        sp = data.get("short_priority") or {}
        spts = float(sp.get("points") or 0.0)
        items.append(("SHORT↑", G if spts > 0 else W, f"+{spts:.0f}" if spts > 0 else ""))

        strip.set_indicators(items)

    def _render_strategies(self, data: dict[str, Any]) -> None:
        tables = []
        for widget_id in ("#strategy-table", "#strategy-table-compact"):
            try:
                tables.append(self.query_one(widget_id, DataTable))
            except Exception:
                continue
        views = {table.id: _capture_table_view(table) for table in tables}
        strategies = list(data.get("strategies") or [])
        sort_key = self.strategy_sort
        if sort_key == "default":
            strategies.sort(key=lambda row: (not bool(row.get("enabled")),
                                             _plain(row.get("key"))))
        else:
            def sort_value(row: dict[str, Any]) -> tuple[Any, str]:
                value: Any
                if sort_key == "STATE":
                    value = STRATEGY_STATE_ORDER.get(_strategy_state(row), 9)
                elif sort_key == "PROX":
                    prox = _proximity_value(row)
                    value = (0, prox) if prox is not None else (1, 0.0)
                elif sort_key == "WR":
                    value = _number(row.get("win_rate"))
                elif sort_key == "DD":
                    value = _number(row.get("max_dd"))
                elif sort_key == "FREQ":
                    value = _number(row.get("annual_trades"), 0.0)
                elif sort_key == "TF":
                    value = (_timeframe_minutes(row.get("timeframe")),
                             _plain(row.get("timeframe")))
                elif sort_key == "R":
                    value = (_number(row.get("tp1_r")),
                             _number(row.get("tp2_r")))
                elif sort_key == "WEIGHT":
                    value = _number(row.get("weight"))
                elif sort_key == "LIVE":
                    value = _number(row.get("live_closed_trades"))
                elif sort_key == "LIVE PNL":
                    value = _number(row.get("live_realized_pnl"))
                elif sort_key == "ON":
                    value = not bool(row.get("enabled"))
                elif sort_key == "TIER":
                    value = _number(row.get("tier"), 99.0)
                elif sort_key == "GOV":
                    gov = row.get("governor") or {}
                    value = (_number(gov.get("level"), -1),
                             _number(gov.get("indicator_level"), -1))
                elif sort_key == "NAME":
                    value = _plain(row.get("name")).casefold()
                elif sort_key == "STATUS":
                    value = _strategy_status(row).casefold()
                elif sort_key == "KEY":
                    value = _plain(row.get("key")).casefold()
                else:
                    value = _plain(row.get(sort_key.lower(), "")).casefold()
                return (value, _plain(row.get("key")))
            if sort_key in ("FREQ", "PROX"):
                known = [row for row in strategies
                         if (row.get("annual_trades") is not None
                             if sort_key == "FREQ" else _proximity_value(row) is not None)]
                unknown = [row for row in strategies
                           if (row.get("annual_trades") is None
                               if sort_key == "FREQ" else _proximity_value(row) is None)]
                known.sort(key=sort_value, reverse=self.strategy_sort_reverse)
                unknown.sort(key=lambda row: _plain(row.get("key")))
                strategies = known + unknown
            else:
                strategies.sort(key=sort_value,
                                reverse=self.strategy_sort_reverse)
        ordered_keys = [_plain(row.get("key")) for row in strategies]
        for table in tables:
            existing = [str(getattr(key, "value", key)) for key in table.rows]
            columns = (COMPACT_STRATEGY_COLUMNS
                       if table.id == "strategy-table-compact" else STRATEGY_COLUMNS)
            if existing != ordered_keys:
                table.clear()
                for row in strategies:
                    values = _strategy_values(
                        row, compact=table.id == "strategy-table-compact")
                    table.add_row(*(_cell(values[column], width, align)
                                    for column, width, align in columns),
                                  key=_plain(row.get("key")))
            for row in strategies:
                key = _plain(row.get("key"))
                if key not in table.rows:
                    continue
                values = _strategy_values(
                    row, compact=table.id == "strategy-table-compact")
                for column, width, align in columns:
                    cell = _cell(values[column], width, align)
                    try:
                        if table.get_cell(key, column) == cell:
                            continue
                    except Exception:
                        pass
                    table.update_cell(key, column, cell)
        for table in tables:
            _restore_table_view(table, views.get(table.id))

    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        """Click a Strategy Desk header to sort; click again to reverse.

        Sorting is display-only, so the read-only cell view supports it too;
        only trade actions are blocked there.
        """
        if event.data_table.id not in ("strategy-table", "strategy-table-compact"):
            return
        key = str(getattr(event.column_key, "value", ""))
        if not key:
            return
        if key == self.strategy_sort:
            self.strategy_sort_reverse = not self.strategy_sort_reverse
        else:
            self.strategy_sort = key
            self.strategy_sort_reverse = key in STRATEGY_SORT_DESC_FIRST
        if self.last_snapshot:
            self._render_strategies(self.last_snapshot)
        self.notify(f"Sort: {key} {'descending' if self.strategy_sort_reverse else 'ascending'}",
                    severity="information")

    def _strategy_row(self, key: str) -> dict[str, Any]:
        for row in self.last_snapshot.get("strategies") or []:
            if _plain(row.get("key")) == key:
                return row
        return {}

    async def _toggle_strategy(self, key: str) -> None:
        row = self._strategy_row(key)
        if not row:
            return
        target = not bool(row.get("enabled"))
        layout = self._resolved_layout()
        table_specs = ([("#strategy-table", STRATEGY_COLUMNS)]
                       if layout == "grid" else
                       [("#strategy-table-compact", COMPACT_STRATEGY_COLUMNS)])
        for widget_id, columns in table_specs:
            try:
                table = self.query_one(widget_id, DataTable)
                on_width = dict((name, width) for name, width, _ in columns)["ON"]
                table.update_cell(key, "ON", Text(
                    _cell("...", on_width, "center"), style="bold #e6edf3"))
            except Exception:
                pass
        response = await asyncio.to_thread(
            request, "strategy_enable" if target else "strategy_disable",
            sock_path=self.sock_path, strategy=key)
        message = str(response.get("message", response.get("status", "")))
        self.notify(message, severity="warning" if response.get("status") != "ok"
                    else "information")
        self.refresh_snapshot()

    def _render_events(self, data: dict[str, Any]) -> None:
        """Render the live decision ticker: why the bot is trading / not trading."""
        ticker = data.get("ticker") or {}
        kind = str(ticker.get("kind", "resting"))
        color_map = {
            "short_ready": "#5aa9ff",
            "long_ready": "#5aa9ff",
            "short_probe": "#e6edf3",
            "long_probe": "#e6edf3",
            "in_position": "#d68cff",
            "resting": "#738794",
            "waiting": "#738794",
        }
        color = color_map.get(kind, "#738794")
        text = ticker.get("text", "")
        self._query_text("events", Text.from_markup(f"[{color}]{text}[/]"))

    def _render_compact_events(self, data: dict[str, Any]) -> None:
        try:
            status = self.query_one("#overview-status-text", Static)
        except Exception:
            return
        fg = data.get("fear_greed") or {}
        value = fg.get("value")
        classification = str(fg.get("value_classification") or "unknown")
        if value is None:
            fg_text = f"F&G — {classification}"
        else:
            fg_text = f"F&G {int(value)} {classification}"
        events = list(data.get("events") or [])
        last_event = _plain(events[-1])[:30] if events else ""
        subtitle = f"{fg_text}  |  {last_event}".strip(" |")[:60]
        try:
            status.border_subtitle = subtitle
        except Exception:
            pass

    def _render_footer(self, data: dict[str, Any]) -> None:
        stamp = datetime.fromtimestamp(float(data.get("timestamp") or 0), timezone.utc)
        elapsed = max(0, int(float(data.get("elapsed_seconds") or 0)))
        hours, remainder = divmod(elapsed, 3600)
        minutes, seconds = divmod(remainder, 60)
        uptime = (f"{hours}h {minutes:02d}m" if hours else
                  f"{minutes}m {seconds:02d}s")
        copiers = max(0, int(data.get("copier_count") or 0))
        copier_limit = max(1, int(data.get("copier_limit") or 5))
        copier_text = f"COPIERS {copiers}/{copier_limit} · {max(0, copier_limit - copiers)} free"
        if self.compact:
            sm = data.get("sub_market") or {}
            active = str(sm.get("active_market") or data.get("market") or "?")
            snipe = "ON" if sm.get("auto_snipe") else "OFF"
            sub_id = str(sm.get("active_sub_id") or sm.get("picked_sub_id") or "—")
            roll_id = str(sm.get("active_roll_id") or "")
            exh = float(sm.get("picked_exhaustion", 0.0) or 0.0)
            exh_flag = "⚠" if sm.get("picked_exhausted") else ""
            self._query_text("footerbar", Text.from_markup(
                f"[#738794]{stamp:%H:%M} UTC[/] [#5aa9ff]●[/] "
                f"{_markup(data.get('engine_version'))} "
                f"{'DRY' if data.get('dry_run') else 'LIVE'}"
                f"[#738794] · MAIN[/] [bold]{_markup(active)}[/]"
                f"[#738794] · SUB[/] {sub_id} {roll_id}"
                f"[#738794] · EXH[/] {exh:.0f}{exh_flag}"
                f"[#738794] · CP {copiers}/{copier_limit} · SNIPE {snipe} · I info[/]"))
            return
        self._query_text("footerbar", Text.from_markup(
            f"[#738794]{stamp:%H:%M:%S} UTC[/]  [#5aa9ff]● live[/]  "
            f"[bold]{_markup(data.get('engine_version'))}[/]  "
            f"[#738794]{'DRY RUN' if data.get('dry_run') else 'LIVE'} · {_markup(data.get('market'))}[/]  "
            f"[#738794]UP {uptime} · {copier_text}[/]  "
            "[#738794]G grid  C cell  A ansi  L live  D dry  T strategy  I info  X broker  [/]"))

    def action_refresh(self) -> None:
        self.refresh_snapshot()

    def action_toggle_strategy(self) -> None:
        """Toggle the selected Strategy Desk row from the keyboard."""
        if self._resolved_layout() == "compact":
            self._read_only_notice()
            return
        table = self._active_strategy_table()
        if table is None:
            return
        if table.row_count == 0:
            return
        coordinate = table.cursor_coordinate
        try:
            cell = table.coordinate_to_cell_key(coordinate)
            key = str(getattr(cell.row_key, "value", ""))
        except Exception:
            return
        if key:
            self.run_worker(self._toggle_strategy(key), exclusive=True)

    def _selected_strategy_key(self) -> str:
        """Return the row key under the Strategy Desk cursor, if any."""
        table = self._active_strategy_table()
        if table is None or table.row_count == 0:
            return ""
        try:
            cell = table.coordinate_to_cell_key(table.cursor_coordinate)
            return str(getattr(cell.row_key, "value", ""))
        except Exception:
            return ""

    def action_strategy_info(self) -> None:
        """Open the full signal/strategy status for the selected row."""
        row = self._strategy_row(self._selected_strategy_key())
        if not row:
            self.notify("Select a Strategy Desk row first", severity="warning")
            return
        self.push_screen(StrategyInfoScreen(row))

    def action_run_mode(self) -> None:
        if not self.last_snapshot:
            self.notify("Engine snapshot unavailable; cannot switch mode",
                        severity="warning")
            return
        current = "LIVE" if not self.last_snapshot.get("dry_run") else "DRY RUN"
        self.push_screen(ModeScreen(current), self._mode_selected)

    def action_copier_testnet_mode(self) -> None:
        enabled = not bool(self.last_snapshot.get("copier_shadow_test_mode"))
        self.run_worker(self._set_copier_testnet_mode(enabled), exclusive=True)

    async def _set_copier_testnet_mode(self, enabled: bool) -> None:
        response = await asyncio.to_thread(
            request, "copier_shadow_test_mode", self.sock_path,
            timeout=30.0, enabled=enabled)
        message = str(response.get("message") or response.get("status") or "No response")
        self.notify(message,
                    severity="information" if response.get("status") == "ok"
                    else "warning", timeout=12)

    def action_set_live(self) -> None:
        self._open_mode("live")

    def action_set_dry(self) -> None:
        self._open_mode("dry")

    def _open_mode(self, target: str) -> None:
        if not self.last_snapshot:
            self.notify("Engine snapshot unavailable; cannot switch mode",
                        severity="warning")
            return
        if bool(self.last_snapshot.get("dry_run")) == (target == "dry"):
            self.notify(f"Already in {'DRY RUN' if target == 'dry' else 'LIVE'} mode",
                        severity="information")
            return
        current = "LIVE" if not self.last_snapshot.get("dry_run") else "DRY RUN"
        self.push_screen(ModeScreen(current, target), self._mode_selected)

    def _mode_selected(self, result: dict[str, Any] | None) -> None:
        if result:
            self.run_worker(self._apply_mode(result), exclusive=True)

    async def _apply_mode(self, result: dict[str, Any]) -> None:
        target = result.get("mode", "dry")
        response = await asyncio.to_thread(
            mode_request, target, self.sock_path,
            result.get("api_key", ""), result.get("api_secret", ""),
            allow_existing_exposure=bool(
                result.get("allow_existing_exposure", False)))
        message = str(response.get("message", response.get("status", "")))
        self.notify(message, severity="warning" if response.get("status") != "ok"
                    else "information")
        if response.get("status") == "needs_credentials":
            current = "LIVE" if not self.last_snapshot.get("dry_run") else "DRY RUN"
            self.push_screen(ModeScreen(current, target), self._mode_selected)
            return
        self.refresh_snapshot()

    def _send(self, action: str, **payload: Any) -> None:
        response = request(action, sock_path=self.sock_path, **payload)
        message = str(response.get("message", response.get("status", "")))
        self.notify(message, severity="warning" if response.get("status") in
                    ("error", "pending_confirmation") else "information")
        self.refresh_snapshot()

    def _close_slot_row(self, row_key: str) -> None:
        try:
            slot_no = int(row_key)
        except (TypeError, ValueError):
            return
        if 11 <= slot_no <= 15:
            sub_slots = ((self.last_snapshot.get("sub_market") or {}).get("slots")
                         or {})
            slot = sub_slots.get(str(slot_no)) or {}
            if slot.get("status") != "open":
                self.notify(f"Sub slot {slot_no} is already empty",
                            severity="information")
                return
            self.run_worker(self._close_action("sub_market_slots_close",
                                               slot_no=slot_no), exclusive=True)
            return
        slot = next((item for item in (self.last_snapshot.get("slots") or [])
                     if int(item.get("slot_no") or 0) == slot_no), None)
        if slot is None:
            return
        if not slot.get("occupied") and not slot.get("long"):
            self.notify(f"Slot {slot_no} is already empty", severity="information")
            return
        if slot.get("long"):
            if not self.last_snapshot.get("long_active"):
                self.notify("Long slot is already empty", severity="information")
                return
        self.run_worker(self._close_action("close_slot", slot=slot_no),
                        exclusive=True)

    async def _close_action(self, action: str, **payload: Any) -> None:
        response = await asyncio.to_thread(
            request, action, sock_path=self.sock_path, **payload)
        message = str(response.get("message", response.get("status", "")))
        self.notify(message, severity="warning" if response.get("status") in
                    ("error", "pending_confirmation") else "information")
        self.refresh_snapshot()

    def action_close_slot(self, slot: int) -> None:
        if self._resolved_layout() == "compact":
            self._read_only_notice()
            return
        self._send("close_slot", slot=slot)

    def action_close_long(self) -> None:
        if self._resolved_layout() == "compact":
            self._read_only_notice()
            return
        self._send("close_long")

    def action_close_broker(self) -> None:
        if self._resolved_layout() == "compact":
            self._read_only_notice()
            return
        self._send("close_broker")

    def action_clear_stats(self) -> None:
        """Ask the engine to reset cumulative stats after explicit confirmation."""
        if self._resolved_layout() == "compact":
            self._read_only_notice()
            return
        self.push_screen(ClearStatsScreen(), self._clear_stats_selected)

    def _governor_config_path(self) -> Path:
        package = Path(__file__).resolve().parents[1]
        return package / "strategy_pool" / "governor_config.json"

    def _load_governor_config(self) -> dict[str, Any]:
        path = self._governor_config_path()
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                return payload
        except (OSError, ValueError):
            pass
        return {
            "schema": "vultr.governor.config.v1", "tolerance": 1.5,
            "levels": {str(level): {"min_wr": wr, "min_trades": 5}
                       for level, wr in zip(range(1, 6), (50, 55, 60, 65, 70))},
        }

    def action_toggle_strategy_desk(self) -> None:
        "Show the Strategy Desk tab (Params | Desk | Watch Zones)."
        try:
            # The desk tabs live in the Consolidated (grid) view. If the board
            # is currently in Cell (compact) view, switch to grid first so the
            # tab strip is actually on-screen and force the desk tab open
            # (only toggle Params<->Desk when already in grid).
            was_compact = self._resolved_layout() != "grid"
            if was_compact:
                self.layout_mode = "grid"
                self._sync_layout()
            tabs = self.query_one("#desk-tabs", TabbedContent)
            if was_compact:
                tabs.active = "tab-desk"
            else:
                tabs.active = ("tab-params" if tabs.active == "tab-desk"
                               else "tab-desk")
            if tabs.active == "tab-desk":
                self.call_after_refresh(self._scroll_desk_into_view)
            if self.last_snapshot:
                self.call_after_refresh(self._repaint)
        except Exception:
            pass
        self.notify("Strategy Desk tab opened", severity="information")

    def _scroll_desk_into_view(self) -> None:
        "Keep the Strategy Desk tab visible in the scrollable board."
        try:
            self.query_one("#board").scroll_to_widget(
                self.query_one("#strategies"), animate=False)
        except Exception:
            pass

    def action_open_parameters(self) -> None:
        self.run_worker(self._open_parameters(), exclusive=True)

    async def _open_parameters(self) -> None:
        response = await asyncio.to_thread(
            request, "market_options", sock_path=self.sock_path, timeout=8.0)
        markets = response.get("markets") if response.get("status") == "ok" else []
        current = str(response.get("market") or
                      (self.last_snapshot or {}).get("market") or "")
        sm_resp = await asyncio.to_thread(
            request, "sub_market_config_get", sock_path=self.sock_path, timeout=8.0)
        sub_market_config = sm_resp.get("config") if sm_resp.get("status") == "ok" else {}
        self.push_screen(GovernorSettingsScreen(
            self._load_governor_config(), list(markets or []), current,
            sub_market_config),
            self._governor_config_selected)

    def _governor_config_selected(self, config: dict[str, Any] | None) -> None:
        if config:
            self.run_worker(self._save_governor_config(config), exclusive=True)

    async def _save_governor_config(self, config: dict[str, Any]) -> None:
        selected_market = str(config.pop("market", "") or "").strip()
        sub_market = config.pop("sub_market", None)
        main_slots = config.pop("main_slots", None)
        if isinstance(main_slots, dict):
            ms_resp = await asyncio.to_thread(
                request, "master_config_save", sock_path=self.sock_path,
                timeout=6.0, main_slots=main_slots)
            if ms_resp.get("status") != "ok":
                self.notify(str(ms_resp.get("message",
                                          "main slot config save failed")),
                            severity="warning")
        if isinstance(sub_market, dict):
            sm_resp = await asyncio.to_thread(
                request, "sub_market_config_save", sock_path=self.sock_path,
                timeout=6.0, config=sub_market)
            if sm_resp.get("status") != "ok":
                self.notify(str(sm_resp.get("message",
                                          "sub-market config save failed")),
                            severity="warning")
        response = await asyncio.to_thread(
            request, "governor_config_save", sock_path=self.sock_path,
            timeout=6.0, config=config)
        if response.get("status") != "ok":
            # The board can still persist the operator's choice when the engine
            # is restarting; the engine reloads this file on its next cycle.
            try:
                path = self._governor_config_path()
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(config, indent=2) + "\n",
                                encoding="utf-8")
                response = {"status": "ok",
                            "message": "Thresholds saved; engine will reload them"}
            except OSError as exc:
                self.notify(f"Could not save parameters: {exc}", severity="error")
                return
        self.notify(str(response.get("message", "Governor thresholds saved")),
                    severity="information")
        current_market = str((self.last_snapshot or {}).get("market") or "")
        if selected_market and selected_market != current_market:
            changed = await asyncio.to_thread(
                request, "market_set", sock_path=self.sock_path,
                timeout=30.0, market=selected_market)
            self.notify(str(changed.get("message", changed.get("status"))),
                        severity="information" if changed.get("status") == "ok"
                        else "warning")

    def _clear_stats_selected(self, confirmed: bool | None) -> None:
        if confirmed:
            self.run_worker(self._clear_stats(), exclusive=True)

    async def _clear_stats(self) -> None:
        response = await asyncio.to_thread(
            request, "clear_stats", sock_path=self.sock_path, force=True)
        status = response.get("status")
        message = str(response.get("message", status or "clear stats"))
        self.notify(message, severity="information" if status == "ok"
                    else "warning")
        if status == "ok" and self.last_snapshot:
            # Show the reset immediately; the 1s snapshot refresh confirms it.
            totals = dict(self.last_snapshot.get("totals") or {})
            totals.update(realized=0.0, daily=0.0, closed_trades=0,
                          win_trades=0)
            self.last_snapshot["totals"] = totals
            for row in self.last_snapshot.get("strategies") or []:
                for key in ("live_closed_trades", "live_win_trades"):
                    row[key] = 0
                row["live_realized_pnl"] = 0.0
            self._render(self.last_snapshot)
        self.refresh_snapshot()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="V14 Textual trading board")
    parser.add_argument("--socket", default=DEFAULT_SOCKET)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--layout", choices=("compact", "grid"), default="grid")
    args = parser.parse_args(argv)
    board = Board(sock_path=args.socket, interval=args.interval)
    board.layout_mode = "grid" if args.layout == "grid" else "compact"
    result = board.run()
    return 42 if result == "ansi" else 0


if __name__ == "__main__":
    raise SystemExit(main())
