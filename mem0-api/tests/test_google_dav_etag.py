# SPDX-License-Identifier: AGPL-3.0-only
"""A compressing front (Apache mod_deflate) suffixes the ETag of a GET answer with `-gzip`; the bare value must come
back, or the conditional PUT that follows a re-read answers 412 (SPEC §317, `dav.conflict` on every update)."""
import pytest

from mem0api.google_dav import _etag


@pytest.mark.parametrize("raw,want", [
    ('"6055a6f5576da61c406f47fc424f52cd-gzip"', "6055a6f5576da61c406f47fc424f52cd"),
    ("6055a6f5576da61c406f47fc424f52cd-br", "6055a6f5576da61c406f47fc424f52cd"),
    ('"abc"', "abc"),
    ("", ""),
    (None, ""),
])
def test_etag_is_bare(raw, want):
    assert _etag(raw) == want
