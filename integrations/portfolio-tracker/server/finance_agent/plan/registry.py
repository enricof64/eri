# SPDX-License-Identifier: MPL-2.0
"""Registries of the plan slices: store factories by name and the table of approved ops. A slice appends to them at import time."""
from __future__ import annotations

from typing import Callable, Dict

from .opsbase import Op

FACTORIES: Dict[str, Callable[[str], object]] = {}        # store name -> factory(dsn)
OPS: Dict[str, Op] = {}                                    # op name -> Op (names are final: SPEC 943.10 table)


def register_store(name: str, factory: Callable[[str], object]) -> None:
    FACTORIES[name] = factory


def register_op(op: Op) -> Op:
    OPS[op.name] = op
    return op
