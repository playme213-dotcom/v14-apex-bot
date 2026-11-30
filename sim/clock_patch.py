#!/usr/bin/env python3
"""Patch imported ``from time import ...`` bindings inside an engine module."""
from __future__ import annotations

import types
from typing import Any


def patch_module_clock(engine_module: Any, clock: Any) -> None:
    """Give the engine a ``time`` module whose clock follows replay time."""
    shim = types.ModuleType("time")
    for name in dir(clock):
        if not name.startswith("_"):
            setattr(shim, name, getattr(clock, name))
    engine_module.time = shim
    for name in ("monotonic", "gmtime", "localtime", "strftime", "sleep"):
        if hasattr(engine_module, name):
            setattr(engine_module, name, getattr(clock, name))
