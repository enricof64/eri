# SPDX-License-Identifier: MPL-2.0
"""No network, no database: `login_proxy` imported straight off disk (same
convention as integrations/portfolio-tracker/server/tests/conftest.py), psycopg a fake module."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
