#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Costruisce il DB del manuale di salute di ERI Health (vedi health_agent/build_manuale.py).

Da una copia del repository:   HEALTH_DATA_DIR=/percorso python integrations/open-wearables/scripts/build_manuale.py
Nel container in produzione:   docker exec health-agent python -m health_agent.build_manuale
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

from health_agent.build_manuale import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
