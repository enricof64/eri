# SPDX-License-Identifier: MPL-2.0
"""Audit P-7: Docker's json-file driver never rotates. Every service of every compose template in the repo
carries a size-capped log, so a year of uptime is not a year of whatever a container printed."""
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]

class _ComposeLoader(yaml.SafeLoader):
    """Compose's `!override` and `!reset` tags (docker-compose.memory.yml, docker-compose.mcp-split.yml): read the value as is."""


def _tagged(loader, tag_suffix, node):
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_scalar(node)


_ComposeLoader.add_multi_constructor("!", _tagged)


def load_compose(text):
    return yaml.load(text, Loader=_ComposeLoader)

FILES = sorted(list(ROOT.glob("docker-compose*.yml")) + [ROOT / "docs-index/deploy/docker-compose.docs.yml",
                                                         ROOT / "noop-bridge/compose.example.yml"])


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_every_service_rotates_its_log(path):
    services = (load_compose(path.read_text(encoding="utf-8")) or {}).get("services") or {}
    assert services
    for name, svc in services.items():
        opts = ((svc.get("logging") or {}).get("options")) or {}
        assert (svc.get("logging") or {}).get("driver") == "json-file", f"{path.name}: {name} has no logging block"
        assert opts.get("max-size") and opts.get("max-file"), f"{path.name}: {name} does not rotate"
