# SPDX-License-Identifier: AGPL-3.0-only
"""No network, no database: `login_proxy` imported straight off disk (same
convention as integrations/wealthfolio/server/tests/conftest.py), psycopg a fake module."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
