# SPDX-License-Identifier: AGPL-3.0-only
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "packages"))
os.environ.setdefault("ATTACH_PURGE_LOOP", "0")
