# SPDX-License-Identifier: MPL-2.0
"""Gradle dependency verification of apps/brain-android (docs/dev/gradle-dependency-verification.md).

With gradle/verification-metadata.xml present Gradle verifies every downloaded artifact and fails the build
on one that has no checksum (strict mode is the default). These tests keep that net from being switched off
by accident, and from going stale when libs.versions.toml moves.
"""
import re
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "apps/brain-android"
XML = APP / "gradle/verification-metadata.xml"
NS = {"g": "https://schema.gradle.org/dependency-verification"}


def _components():
    tree = ET.parse(XML)
    return {(c.get("group"), c.get("name"), c.get("version")) for c in tree.getroot().iterfind(".//g:component", NS)}


def test_metadata_exists_and_verifies_checksums_with_sha256():
    root = ET.parse(XML).getroot()
    assert root.find("g:configuration/g:verify-metadata", NS).text == "true"
    assert root.find("g:configuration/g:verify-signatures", NS).text == "false"
    algos = {e.tag.split("}")[1] for e in root.iterfind(".//g:component//*", NS) if e.get("value")}
    assert algos == {"sha256"}, algos


def test_no_artifact_is_trusted_wholesale():
    # <trust group=...> disables the check for a whole group; the only ones allowed are listed here, with the reason.
    root = ET.parse(XML).getroot()
    trusted = [t.attrib for t in root.iterfind("g:configuration/g:trusted-artifacts/g:trust", NS)]
    assert trusted == [], trusted


def test_verification_is_not_switched_off_anywhere():
    off = re.compile(r"dependency[-.]verification(?:[\"'=\s:]+)(?:off|lenient)|dependency-verification[= ]+(?:off|lenient)", re.I)
    files = [APP / "gradle.properties", *ROOT.glob(".github/**/*.yml"), *ROOT.glob(".github/**/*.sh"), *ROOT.glob(".github/**/*.gradle"), *APP.glob("*.gradle.kts")]
    for f in files:
        if f.is_file():
            assert not off.search(f.read_text()), f"{f.relative_to(ROOT)} turns Gradle dependency verification off"


def test_every_catalog_library_and_plugin_version_has_its_checksums():
    cat = tomllib.loads((APP / "gradle/libs.versions.toml").read_text())
    versions = cat["versions"]
    have = _components()
    missing = []
    for alias, lib in cat.get("libraries", {}).items():
        ver = lib.get("version")
        if isinstance(ver, dict):
            ver = versions.get(ver.get("ref")) or ver.get("strictly") or ver.get("require")
        if not ver:
            continue
        group, name = lib["module"].split(":") if "module" in lib else (lib["group"], lib["name"])
        if (group, name, ver) not in have:
            missing.append(f"{group}:{name}:{ver}")
    for alias, plug in cat.get("plugins", {}).items():
        ver = plug.get("version")
        if isinstance(ver, dict):
            ver = versions.get(ver.get("ref"))
        if ver and not any(g == plug["id"] and v == ver for g, _n, v in have):
            missing.append(f"plugin {plug['id']}:{ver}")
    assert not missing, "regenerate gradle/verification-metadata.xml (docs/dev/gradle-dependency-verification.md): " + ", ".join(missing)


def test_linux_runner_variants_are_recorded_next_to_the_mac_ones():
    # Generated on a Mac, the file would hold only the osx aapt2 / macOS Kotlin/Native compiler, and the Linux CI jobs would fail on them.
    names = {a.get("name") for a in ET.parse(XML).getroot().iterfind(".//g:artifact", NS)}
    for pattern in (r"aapt2-.*-osx\.jar", r"aapt2-.*-linux\.jar", r"kotlin-native-prebuilt-.*-macos-aarch64\.tar\.gz", r"kotlin-native-prebuilt-.*-linux-x86_64\.tar\.gz"):
        assert any(re.fullmatch(pattern, n) for n in names), pattern
