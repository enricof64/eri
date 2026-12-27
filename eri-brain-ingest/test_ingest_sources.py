# SPDX-License-Identifier: MPL-2.0
"""The ingest cycle's sources are declared by the connectors (C-5), and an add-on can ship its own."""
from __future__ import annotations

import os
import sys
import textwrap
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from test_support import _async_stub, _IngestCase, _run

# The literal list run_all used before the sources came from the connectors: same ids, same order.
EXPECTED = ["paperless", "affine", "nextcloud", "webdav", "hinotes", "siyuan", "notes", "monica", "pim",
            "dawarich", "immich", "monica-photo-link", "wearables", "calendar",
            "local_folder", "gdrive", "digest"]


class TestSourcesFromConnectors(_IngestCase):
    def test_job_list_is_the_historical_one(self):
        from ingest_core import cycle
        self.assertEqual([name for name, _ in cycle._jobs()], EXPECTED)

    def test_every_job_is_the_function_of_the_cycle_module(self):
        """Built-in sources resolve to this module's own names, so stubs reach them."""
        from ingest_core import cycle
        jobs = dict(cycle._jobs())
        self.assertIs(jobs["paperless"], cycle.ingest_paperless)
        self.assertIs(jobs["monica-photo-link"], cycle.link_photos_to_monica)
        self.assertIs(jobs["digest"], cycle.ingest_daily_digest)
        self.assertIs(jobs["gdrive"], cycle.ingest_gdrive)


class TestAddOnSource(_IngestCase):
    CONNECTOR = textwrap.dedent('''
        from brain_core.connectors.base import Connector, field

        class Weather(Connector):
            key = "weather_station"
            label = "Weather station"
            summary = "An invented add-on source."
            fields = [field("url", "URL", "url")]
            ingest_sources = (("weather_station", "_weather_source:ingest_weather", 500),)
    ''')

    def _load(self, source_text):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        Path(tmp.name, "weather_station.py").write_text(self.CONNECTOR)
        Path(tmp.name, "_weather_source.py").write_text(source_text)
        from brain_core.connectors import registry
        self.addCleanup(registry.reload)            # runs AFTER the environment is restored (LIFO)
        patcher = mock.patch.dict(os.environ, {"ERI_EXTRA_CONNECTORS": tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        registry.reload()
        self.addCleanup(lambda: sys.modules.pop("_weather_source", None))

    def test_addon_source_runs_between_gdrive_and_digest(self):
        self._load("RAN = []\nasync def ingest_weather():\n    RAN.append(1)\n")
        from ingest_core import cycle
        names = [n for n, _ in cycle._jobs()]
        self.assertEqual(names, EXPECTED[:-1] + ["weather_station", "digest"])
        _run(dict(cycle._jobs())["weather_station"]())
        self.assertEqual(sys.modules["_weather_source"].RAN, [1])

    def test_broken_connector_file_is_skipped_not_fatal(self):
        self._load("RAN = []\nasync def ingest_weather():\n    pass\n")
        Path(os.environ["ERI_EXTRA_CONNECTORS"], "bad.py").write_text("raise RuntimeError('boom')\n")
        from brain_core.connectors import registry
        registry.reload()
        self.assertIn("weather_station", registry.all_connectors())

    def test_broken_addon_source_fails_alone(self):
        self._load("raise RuntimeError('boom')\n")
        from ingest_core import cycle
        func = dict(cycle._jobs())["weather_station"]
        with self.assertRaises(RuntimeError):
            _run(func())
