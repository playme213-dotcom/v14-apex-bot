import pandas as pd
import numpy as np
import time

def calculate_fisher(high, low, period=10):
    med_price = (high + low) / 2.0
    min_l = low.rolling(period).min()
    max_h = high.rolling(period).max()
    val_raw = (med_price - min_l) / (max_h - min_l + 1e-9) - 0.5
    val_arr = np.nan_to_num(val_raw.values, nan=0.0)
    n = len(val_arr)
    value = np.zeros(n)
    fisher = np.zeros(n)
    for i in range(1, n):
        v = 0.66 * val_arr[i] + 0.67 * value[i-1]
        v = max(min(v, 0.999), -0.999)
        value[i] = v
        fish = 0.5 * np.log((1.0 + v) / (1.0 - v)) + 0.5 * fisher[i-1]
        fisher[i] = fish
    return pd.Series(fisher, index=high.index)

def calculate_stoch_rsi(close, rsi_period=14, stoch_period=14, k_period=3, d_period=3):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(rsi_period).mean()
    loss = (-delta.clip(upper=0)).rolling(rsi_period).mean()
    rs = gain / (loss + 1e-9)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    rsi_low = rsi.rolling(stoch_period).min()
    rsi_high = rsi.rolling(stoch_period).max()
    stoch = 100.0 * (rsi - rsi_low) / (rsi_high - rsi_low + 1e-9)
    k = stoch.rolling(k_period).mean()
    d = k.rolling(d_period).mean()
    return k, d

def calculate_dpo(close, period=20):
    shift_k = int(period / 2 + 1)
    sma = close.rolling(period).mean()
    dpo = close - sma.shift(shift_k)
    return dpo

def calculate_cmo(close, period=14):
    diff = close.diff()
    pos = diff.clip(lower=0)
    neg = (-diff).clip(lower=0)
    su = pos.rolling(period).sum()
    sd = neg.rolling(period).sum()
    cmo = 100.0 * (su - sd) / (su + sd + 1e-9)
    return cmo

print("Indicator definitions ready.")
