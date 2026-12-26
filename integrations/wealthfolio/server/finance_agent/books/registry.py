# SPDX-License-Identifier: MPL-2.0
"""Store factories and approved ops of the books (the same shape as `plan/registry.py`, kept apart so the books gate and proxy separately)."""
from __future__ import annotations

from typing import Callable, Dict

from ..plan.opsbase import Op

FACTORIES: Dict[str, Callable[[str], object]] = {}
OPS: Dict[str, Op] = {}
SHEETS: Dict[str, Callable] = {}          # op name -> async (ctx, person, clean args) -> the confirmation sheet returned beside the preview


def register_store(name: str, factory: Callable[[str], object]) -> None:
    FACTORIES[name] = factory


def register_op(op: Op) -> Op:
    OPS[op.name] = op
    return op
