"""Shared test setup for tests/ (shared/, mcp servers).

The install owner has no hard-coded default any more (BRAIN_DEFAULT_USER,
neutral fallback "owner"): these tests are written for the fixture user
`alice`, so they pin it before any module reads it at import.
"""
import os

os.environ.setdefault("BRAIN_DEFAULT_USER", "alice")
