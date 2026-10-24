#!/usr/bin/env python3
"""Costruisce il DB del manuale di cucina di ERI Chef (vedi chef_agent/build_manuale.py).

Da una copia del repository:   CHEF_DATA_DIR=/percorso python chef-agent/scripts/build_manuale.py
Nel container in produzione:   docker exec chef-agent python -m chef_agent.build_manuale
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chef_agent.build_manuale import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
