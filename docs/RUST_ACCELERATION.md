# Rust Acceleration

The bot uses a hybrid boundary: Python owns exchange I/O, orders, Governor
state, copier logic, Telegram, and the Textual board. Rust owns the repeated
pure numeric kernels: the sub-market bearish scanner and the KDJ peak-exhaustion
indicator used by `KDJ_PEAK_EXHAUSTION`.

## Implemented kernel

`rust/v14_core` is a PyO3 extension loaded by `live/rust_accel.py`:

- RSI(14), simple rolling gain/loss definition matching the existing engine.
- ATR(14).
- Supertrend direction with multiplier `3.0`.
- EMA(20).
- ADX(14).
- KDJ(9,3,3) series plus peak-exhaustion trigger/proximity (`kdj_peak_exhaustion`).

`PluginSlotEngine._bearish_score()` calls the market-feature kernel and the KDJ
strategy calls the KDJ kernel. If `v14_core` is not installed,
`live/rust_accel.py` uses Python fallbacks with the same formulas and episode
state machine, so triggers and proximity are identical. Trading decisions remain
in Python.

## Build locally

```bash
source "$HOME/.cargo/env"
python3 -m pip install --user --break-system-packages 'maturin>=1.7,<2'
./scripts/build_rust_core.sh
```

The helper builds an abi3 wheel and installs it into the selected Python
interpreter. For a venv, override the interpreter explicitly:

```bash
PYTHON=./venv/bin/python ./scripts/build_rust_core.sh
```

## Parity and performance

Parity tests compare the Rust kernel and Python fallback against the legacy
pandas calculations:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tests/test_rust_accel.py -p no:cacheprovider -q
```

Measured on the local workspace:

- 120-bar `_bearish_score`: about `3.25x` faster (`513 us` vs `1670 us`).
- 524,161-bar feature arrays: about `25x` faster (`0.104s` vs `2.65s`).
- Peak RSS for the isolated full-year feature call: about `89 MB` vs `160 MB`.

These figures cover the numeric kernel. A full backtest still loads pandas
stateframes and strategy objects, so a major RAM reduction requires chunked
or columnar backtest ingestion in a later change.
