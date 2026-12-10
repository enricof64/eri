# SPDX-License-Identifier: AGPL-3.0-only
"""Compose Multiplatform string resources are NOT Android resources: a backslash-escaped apostrophe is shown literally.

Android's `values/strings.xml` needs `\\'`; `composeResources/**/*.xml` must use a plain `'` (the Italian model picker
showed «Parte dall\\'impostazione del modello.»). Fails on any such escape in every locale.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "apps" / "brain-android"


def test_no_backslash_apostrophe_in_compose_resources():
    bad = []
    for f in ROOT.rglob("composeResources/**/*.xml"):
        if "/build/" in f.as_posix():
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if "\\'" in line:
                bad.append(f"{f.relative_to(ROOT)}:{n}")
    assert not bad, "use a plain apostrophe in Compose resources: " + ", ".join(bad[:10])
