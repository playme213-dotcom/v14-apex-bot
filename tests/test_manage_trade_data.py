import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import manage_trade_data as m


def _write(path):
    path.write_text(
        "mode,strategy,entry_ts,slot_no,reward_r,exit_ts\n"
        "shadow,A,1,1,0.5,200\n"
        "shadow,A,1,1,0.5,200\n"
        "shadow,B,2,1,0.05,300\n"
        "live,C,3,2,-2.0,400\n", encoding="utf-8")


def test_dedupe_and_prune(tmp_path):
    p = tmp_path / "t.csv"; _write(p)
    m.dedupe(p)
    _, rows = m.load(p)
    assert len(rows) == 3
    m.prune_low(p, 0.10)
    _, rows = m.load(p)
    assert len(rows) == 2
    assert {r["strategy"] for r in rows} == {"A", "C"}
