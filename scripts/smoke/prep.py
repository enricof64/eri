#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Owners and modes of the throwaway volumes (docs/operate/share-gateway.md): Files uid 10001, gateway uid 10002 + group 10003,
search gateway uid 10004. The share areas are group 10003 and setgid, 2750, both of them."""
import os


def mk(path, uid, gid, mode):
    os.makedirs(path, exist_ok=True)
    os.chown(path, uid, gid)
    os.chmod(path, mode)


mk("/data", 10001, 10001, 0o755)
mk("/data/vol", 10001, 10001, 0o755)
mk("/data/vol/.eri", 10001, 10001, 0o755)
mk("/data/vol/.eri/shares", 10001, 10003, 0o2750)
mk("/data/vol/.eri/shares-work", 10001, 10003, 0o2750)
mk("/state", 10002, 10003, 0o750)
mk("/search-data", 10004, 10004, 0o750)
