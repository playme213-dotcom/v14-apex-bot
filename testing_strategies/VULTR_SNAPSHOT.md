# Vultr Strategy Snapshot (2026-12-01)

Server: `root@45.76.202.148:/root/v14-bot` (version `v14.8.2`).

The 16 plugin files in this folder were copied from the server's active
`strategies/` directory. Their SHA-256 digests matched the server files at the
time of the snapshot, so offline results model the deployed strategies rather
than a locally reconstructed set.

## Enabled selection

```text
BB_UPPER_REJECT
CARTER_SQZ
CMO_SNIPER
CMO_VOLBAND
CVD_ACCEL_SNIPER
DONCHIAN_FAIL
FRACTAL_WAV
FT_SNIPER
FT_STOCH
HILBERT_CREST
MFI_STOCH
OBI_ROUND_1
OBI_ROUND_25
PROP_VWAS
TAKER_DELTA_BURST
VOL_SPIKE_FADE
```

`strategy_pool/selection.json` is authoritative. The server's saved
`bot_statistics.json` still lists a stale four-strategy `strategy_selection`;
do not use that field as the active set.

## Offline baseline

Command:

```bash
python3 slot_engine_offline_testing.py --strategy-dir testing_strategies \
  --start-index 15000 --run-id vultr16_fixed --quiet
```

Result over 509,161 one-minute bars:

| Metric | Value |
| --- | ---: |
| Return | +142.96% |
| Closed trades | 1,220 |
| Win rate | 70.74% |
| Profit factor | 1.843 |
| Max drawdown | 30.19% |
| Short entries | 449 |
| Fees | $144.58 |

Short entries by strategy:

| Strategy | Entries |
| --- | ---: |
| PROP_VWAS | 88 |
| CVD_ACCEL_SNIPER | 80 |
| TAKER_DELTA_BURST | 70 |
| CARTER_SQZ | 54 |
| OBI_ROUND_1 | 53 |
| OBI_ROUND_25 | 36 |
| DONCHIAN_FAIL | 24 |
| VOL_SPIKE_FADE | 22 |
| BB_UPPER_REJECT | 18 |
| FT_STOCH | 4 |

The first baseline run (`vultr16_baseline`) incorrectly showed only the
`LONG_BULL` overlay because the offline dispatcher compared total short-slot
capacity against capacity instead of counting occupied slots. The fix is in
`slot_engine_offline_testing.py`; use `vultr16_fixed` as the baseline.

## Optimized ATR profile

The current offline default uses a 4H ATR stop and TP1, a 1D ATR final target,
and a 33% TP1 trim. The 06:00-12:00 UTC long window with 1H ADX >= 20 produced
the best full-year result:

| Metric | Baseline | Optimized ATR |
| --- | ---: | ---: |
| Return | +142.96% | **+146.42%** |
| Closed trades | 1,220 | 1,227 |
| Win rate | 70.74% | 70.50% |
| Profit factor | 1.843 | **1.862** |
| Max drawdown | 30.19% | 30.37% |
| Long PnL | +$55.87 | **+$64.97** |

Reproduce with:

```bash
python3 slot_engine_offline_testing.py --strategy-dir testing_strategies \
  --start-index 15000 --run-id final_atr_default --quiet
```

## File digests

```text
7fc6d6bc4d99a5f34b902b49e4dd7ab56a7c3ba44406e863bb08c16c6be00c9e  bb_upper_reject.py
69bbfd1b8c2a19d2602530483ad791846c6cdbb3a153267a92958a9704234970  carter_sqz.py
bbca731b57a14721b0233b6eb41a521606cd056222557c6cc0f981d6232e1e1f  cmo_sniper.py
e437973c3ff5db9ec4629f13626a97426369762c91f9941e7776a21c04ea7191  cmo_volband.py
297dc251eebf8bf9abb2103ca4d0af8773658923a253a0be767499561bf2c2dd  cvd_accel_sniper.py
e81364698ddc65ec29147d70a0dc336c3f0bfab9974f550f0854bad95a6cab26  donchian_fail.py
71829b959a1a63794468f60cf0a7511914298a305b29d8f0f9d016dc2061735d  fractal_wav.py
2ce31eda10740e0001d3b488f1e777d0268604ca7e85df8fdeaa8183028b2ef1  ft_sniper.py
d2d8a1173170d3fe06d7648a71c465a6e1a9b4c10d317853fb86305d8e706c6c  ft_stoch.py
b82c4f8305f8e7cff7d63a1339a9d99d8ed4e3682440a2c353524041101c70f9  hilbert_crest.py
7a1b12dfa302db060df9bcee169f85743b1fb5b1a69698764163153ba3fc2409  mfi_stoch.py
529606c6a2210e7e2f8b4f6b78d386ff82c955948582e23146a5b9246e7cca11  obi_round_1.py
d1e6450eb176f1166a3265895a34548885d033f8f0c26914f09d9fb6183af48f  obi_round_25.py
f718be4ef3b648e2b2527c39dc0c033e7683f16404fb8688b5bf0fc0e349d117  prop_vwas.py
a6dddb9d5f2882cffcb1ff7159e19cc9e2aa8bda582c9f0ee80b6aba8d8b10f3  taker_delta_burst.py
b9ad7ae430284947fbb9991ccaae692bffe6f9452c34ee711ca1a1b537eb9924  vol_spike_fade.py
```
