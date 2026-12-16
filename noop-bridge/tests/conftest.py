# SPDX-License-Identifier: MPL-2.0
"""compat_env lives in shared/ (the image copies it next to the package): put it on the path."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared"))
