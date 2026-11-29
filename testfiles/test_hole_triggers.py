import pandas as pd
import numpy as np

# Load data and check the 34 candidate trades of baseline
import run_sprint23_liquidity_hole as s23

# Let's inspect what hole_q20_arr has for the baseline trades
# We can check how many times hole_q20_arr is True
print("Total hole_q20_arr True:", s23.hole_q20_arr.sum())
print("Total hole_q30_arr True:", s23.hole_q30_arr.sum())
print("Total hole_q10_arr True:", s23.hole_q10_arr.sum())
print("Total dense_liq_neg_arr True:", s23.dense_liq_neg_arr.sum())
