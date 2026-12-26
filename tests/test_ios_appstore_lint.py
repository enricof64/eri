# SPDX-License-Identifier: MPL-2.0
"""scripts/ios-appstore-lint.py: the real tree is clean, and each rule fires on a small synthetic tree."""
import importlib.util
import plistlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ios_appstore_lint", ROOT / "scripts/ios-appstore-lint.py")
lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint)

GEN = """APPS = [
  { name: 'ERIDemo', display: 'ERI Demo', bundle: 'x.demo', module: 'app-ios-demo',
    framework: 'X', mic: 'ERI Demo listens when you dictate a note.', camera: nil, ldflags: '', extra: [],
    strings: %w[InfoPlist.strings] },
].freeze
"""
MANIFEST = {
    "NSPrivacyTracking": False, "NSPrivacyTrackingDomains": [], "NSPrivacyCollectedDataTypes": [],
    "NSPrivacyAccessedAPITypes": [
        {"NSPrivacyAccessedAPIType": "NSPrivacyAccessedAPICategoryUserDefaults", "NSPrivacyAccessedAPITypeReasons": ["CA92.1"]}],
}
INFO = {
    "ITSAppUsesNonExemptEncryption": False,
    "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    "UIBackgroundModes": ["remote-notification"],
}
KT = "import platform.AVFAudio.AVAudioSessionCategoryPlayAndRecord\nval d = NSUserDefaults.standardUserDefaults\n"


def write_plist(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(data))


def tree(tmp: Path, info=None, manifest=None, kt=KT, gen=GEN, en_strings=True):
    ios = tmp / "apps/brain-ios"
    (ios / "ERIDemo").mkdir(parents=True)
    (ios / "generate-xcodeproj.rb").write_text(gen)
    write_plist(ios / "ERIDemo/Info.plist", INFO if info is None else info)
    write_plist(ios / "Shared/PrivacyInfo.xcprivacy", MANIFEST if manifest is None else manifest)
    for lang, txt in (("en", "ERI Demo listens when you dictate a note."), ("it", "ERI Demo ascolta quando detti una nota.")):
        s = ios / f"ERIDemo/{lang}.lproj/InfoPlist.strings"
        s.parent.mkdir(parents=True)
        body = '"NSLocalNetworkUsageDescription" = "%s";\n' % ("ERI Demo connects to your ERI server on your home network." if lang == "en" else "ERI Demo si collega al tuo server ERI nella rete di casa.")
        if en_strings:
            body += '"NSMicrophoneUsageDescription" = "%s";\n' % txt
        s.write_text(body)
    mod = tmp / "apps/brain-android/app-ios-demo"
    (mod / "src/iosMain").mkdir(parents=True)
    (mod / "build.gradle.kts").write_text("")
    (mod / "src/iosMain/A.kt").write_text(kt)
    return tmp


def run(tmp):
    errs, _ = lint.lint(tmp)
    return "\n".join(errs)


def test_real_tree_is_clean():
    errs, _ = lint.lint(ROOT)
    assert errs == []


def test_synthetic_tree_is_clean(tmp_path):
    assert run(tree(tmp_path)) == ""


def test_arbitrary_loads_rejected(tmp_path):
    info = dict(INFO, NSAppTransportSecurity={"NSAllowsArbitraryLoads": True, "NSAllowsLocalNetworking": True})
    assert "NSAllowsArbitraryLoads" in run(tree(tmp_path, info=info))


def test_missing_export_compliance(tmp_path):
    info = {k: v for k, v in INFO.items() if k != "ITSAppUsesNonExemptEncryption"}
    assert "ITSAppUsesNonExemptEncryption" in run(tree(tmp_path, info=info))


def test_unused_usage_string_rejected(tmp_path):
    out = run(tree(tmp_path, kt="val d = NSUserDefaults.standardUserDefaults\n"))
    assert "NSMicrophoneUsageDescription is declared but nothing" in out


def test_used_api_without_key_rejected(tmp_path):
    gen = GEN.replace("mic: 'ERI Demo listens when you dictate a note.'", "mic: nil")
    out = run(tree(tmp_path, gen=gen, en_strings=False))
    assert "NSMicrophoneUsageDescription is not declared" in out


def test_missing_localisation(tmp_path):
    assert "no string in en.lproj" in run(tree(tmp_path, en_strings=False))


def test_tracking_and_bad_reason(tmp_path):
    m = dict(MANIFEST, NSPrivacyTracking=True)
    m["NSPrivacyAccessedAPITypes"] = [{"NSPrivacyAccessedAPIType": "NSPrivacyAccessedAPICategoryUserDefaults", "NSPrivacyAccessedAPITypeReasons": ["ZZZ.9"]}]
    out = run(tree(tmp_path, manifest=m))
    assert "NSPrivacyTracking must be false" in out and "ZZZ.9" in out


def test_undeclared_required_reason_api(tmp_path):
    m = dict(MANIFEST, NSPrivacyAccessedAPITypes=[])
    assert "does not declare it" in run(tree(tmp_path, manifest=m))


def test_background_mode_and_forbidden_key(tmp_path):
    info = dict(INFO, UIBackgroundModes=["location"], NSUserTrackingUsageDescription="x y z w v")
    out = run(tree(tmp_path, info=info))
    assert "background mode 'location'" in out and "NSUserTrackingUsageDescription" in out


def test_beta_wording_rejected(tmp_path):
    gen = GEN.replace("listens when you dictate a note.", "listens in this beta build today.")
    assert "placeholder/beta wording" in run(tree(tmp_path, gen=gen))


def test_metadata_limits_and_names(tmp_path):
    tree(tmp_path)
    d = tmp_path / "docs/release/app-review/metadata/demo"
    d.mkdir(parents=True)
    good = "# x\n\n## Name\nERI Demo\n\n## Subtitle\nShort\n\n## Promotional text\nPromo\n\n## Description\nText\n\n## Keywords\na,b,c\n\n## What's new\nNew\n"
    for lang in ("en", "it", "fr"):
        (d / f"{lang}.md").write_text(good)
    assert run(tmp_path) == ""
    (d / "it.md").write_text(good.replace("Short", "x" * 31).replace("a,b,c", "a, b,c"))
    (d / "fr.md").write_text(good.replace("ERI Demo", "Other").replace("New", "beta build"))
    out = run(tmp_path)
    assert "'Subtitle' is 31 characters" in out and "without spaces" in out
    assert "differs from the app's display name" in out and "placeholder or beta wording" in out
