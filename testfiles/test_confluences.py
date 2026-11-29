import sys
sys.path.insert(0, '/home/local-ai/v21')
from test_wavelet_ensemble import sig_kalman_itrend, sig_fcb, sig_hilbert, sig_wavelet_turn, run_simulation

confluences = {
    'Confluence Kalman + Fractal': sig_kalman_itrend & sig_fcb,
    'Confluence Kalman + Wavelet': sig_kalman_itrend & sig_wavelet_turn,
    'Confluence Fractal + Wavelet': sig_fcb & sig_wavelet_turn,
    'Confluence Hilbert + Any': sig_hilbert & (sig_kalman_itrend | sig_fcb | sig_wavelet_turn),
}

for name, sig in confluences.items():
    r = run_simulation(sig, tp1_mult=2.2, tp2_mult=4.5, be_mult=1.0, min_vol=1.20, cooldown=30)
    print(f"{name:28s} | Trades: {r['trades']:3d} | WR: {r['win_rate']:5.2f}% | PnL: ${r['net_pnl']:8.2f} | PF: {r['pf']:5.3f} | Max DD: {r['max_dd']:6.2f}% | Calmar: {r['calmar']:5.2f}")
