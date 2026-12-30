"""4h bottom-exhaustion scoring: causal, advisory, and cluster-based."""

import numpy as np
import pandas as pd

from live import bottom_detector


def _frame(closes):
    close = np.asarray(closes, dtype=float)
    high = close + 0.2
    low = close - 0.2
    volume = np.full(len(close), 1000.0)
    return pd.DataFrame({"timestamp": np.arange(len(close)),
                         "open": close, "high": high, "low": low,
                         "close": close, "volume": volume})


def test_insufficient_history_is_no_data():
    result = bottom_detector.evaluate_frame(_frame(np.linspace(100, 99, 20)))
    assert result["ok"] is False
    assert result["label"] == "NO DATA"


def test_monotonic_downtrend_scores_bottom_cluster():
    result = bottom_detector.evaluate_frame(_frame(np.linspace(100, 60, 120)))
    assert result["ok"] is True
    assert result["score"] >= 65
    # Oversold alone is not a confirmed bottom: a still-falling knife is a
    # watch, not a reversal call.
    assert result["label"] == "BOTTOM WATCH"
    assert result["recovered"] is False
    assert "RSI<=30" in result["evidence"]


def test_uptrend_is_not_a_bottom():
    result = bottom_detector.evaluate_frame(_frame(np.linspace(60, 100, 120)))
    assert result["ok"] is True
    assert result["label"] == "NO BOTTOM"


def test_incomplete_bar_is_dropped():
    frame = _frame(np.linspace(100, 60, 120))
    baseline = bottom_detector.evaluate_frame(frame)
    with_partial = frame.copy()
    # A wild in-progress bar must not change the completed-bar score.
    with_partial.loc[len(with_partial) - 1, "close"] = 10.0
    with_partial.loc[len(with_partial) - 1, "low"] = 9.0
    assert bottom_detector.evaluate_frame(with_partial)["score"] == baseline["score"]


def test_book_absorption_adds_score_without_faking_recovery():
    frame = _frame(np.full(120, 80.0))
    candle_only = bottom_detector.evaluate_frame(frame)
    with_book = bottom_detector.evaluate_frame(frame, book={
        "imbalance": 0.20,
        "bid_usd": 60_000_000.0,
        "ask_usd": 50_000_000.0,
        "bid_wall_usd": 10_000_000.0,
        "ask_wall_usd": 2_000_000.0,
    })
    assert with_book["score"] == candle_only["score"] + 25
    assert "bid imbalance" in with_book["evidence"]
    # Absorption is supportive evidence, not a reversal confirmation by itself.
    assert with_book["recovered"] is False
    assert with_book["label"] == "BOTTOM WATCH"
