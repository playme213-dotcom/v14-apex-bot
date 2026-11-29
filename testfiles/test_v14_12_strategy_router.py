"""Unit tests for V14_12_STRATEGY_DYNAMIC_ROUTER_FINAL.py"""
import os, sys, unittest
from unittest.mock import MagicMock
import pandas as pd, numpy as np

WORKSPACE = "/home/local-ai/v21"
sys.path.insert(0, WORKSPACE)
STRATEGY_PATH = os.path.join(WORKSPACE, "v14 strategy", "deploy",
    "V14_12_STRATEGY_DYNAMIC_ROUTER_FINAL.py")

def load_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("v14_router", STRATEGY_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

class TestSyntax(unittest.TestCase):
    def test_file_exists(self):
        self.assertTrue(os.path.isfile(STRATEGY_PATH))
    def test_python_syntax_valid(self):
        import py_compile
        py_compile.compile(STRATEGY_PATH, doraise=True)

class TestInstantiation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module()
    def setUp(self):
        self.strat = self.mod.UserStrategy()
    def test_class_exists(self):
        self.assertTrue(hasattr(self.mod, "UserStrategy"))
    def test_defaults(self):
        s = self.strat
        self.assertEqual(s.settle, "usdt")
        self.assertEqual(s.market, "SOL_USDT")
        self.assertEqual(s.interval, "1m")
        self.assertEqual(s.mode, "DYNAMIC_ROUTER_12_STRATEGY")
        self.assertEqual(s.confidence_leverage_mode, "TIERED_CONFIDENCE_LEVERAGE")
        self.assertEqual(s.frequency_preset, "MED_FREQ_BALANCED_PRESET")
        self.assertEqual(s.base_leverage, 3)
        self.assertTrue(s.dynamic_leverage_enabled)
        self.assertEqual(s.base_risk_pct, 0.048)
        self.assertFalse(s.in_position)
        self.assertEqual(s.entry_price, 0.0)
        self.assertEqual(s.active_strategy_route, "NONE")
        self.assertEqual(s.active_confidence_score, 0)
        self.assertEqual(s.effective_leverage, 3)
        self.assertEqual(s.last_exit_bar, -999999)
    def test_init_sets_params(self):
        ctx = MagicMock()
        ctx.params = {"settle":"usdt","market":"SOL_USDT","interval":"5m",
            "mode":"ALL_POSITIVE_STRATEGIES_ONLY",
            "confidence_leverage_mode":"LINEAR_CONFIDENCE_LEVERAGE",
            "frequency_preset":"LOW_FREQ_PROP_PRESET","base_leverage":5,
            "dynamic_leverage_enabled":False,"base_risk_pct":0.02}
        self.strat.init(ctx)
        self.assertEqual(self.strat.interval, "5m")
        self.assertEqual(self.strat.mode, "ALL_POSITIVE_STRATEGIES_ONLY")
        self.assertEqual(self.strat.confidence_leverage_mode, "LINEAR_CONFIDENCE_LEVERAGE")
        self.assertEqual(self.strat.frequency_preset, "LOW_FREQ_PROP_PRESET")
        self.assertEqual(self.strat.base_leverage, 5)
        self.assertFalse(self.strat.dynamic_leverage_enabled)
        self.assertEqual(self.strat.base_risk_pct, 0.02)