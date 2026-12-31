#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""App Store readiness lint for the ERI iOS apps (runs on Linux, standard library only).

Checks what App Review and App Store Connect reject automatically, from the committed sources:

  * every `*.plist` / `*.xcprivacy` under apps/brain-ios parses;
  * Shared/PrivacyInfo.xcprivacy: tracking is false, no tracking domains, every required-reason category has valid
    reason codes, and every category the code visibly uses is declared (the Kotlin/Native runtime uses a few more:
    those are allowed to be declared without a visible use);
  * the *effective* Info.plist of each app = apps/brain-ios/<App>/Info.plist + the `INFOPLIST_KEY_*` texts that
    generate-xcodeproj.rb writes for each app (mic, camera, location, local network): ITSAppUsesNonExemptEncryption
    is set, ATS is never "arbitrary loads" (only NSAllowsLocalNetworking), background modes are the two the apps
    use and each is backed by code or a push entitlement, no tracking key;
  * usage-description strings: a key is present when the code of the app (its own iosMain plus the Gradle modules
    it depends on) uses the matching API, and absent when nothing uses it; every key has an en and an it string in
    <App>/{en,it}.lproj/InfoPlist.strings; texts are honest (no placeholder, no "beta", no "TODO");
  * store metadata (docs/release/app-review/metadata/<app>/<lang>.md, when present): App Store Connect length limits, the
    name matches the app's display name, comma-separated keywords without spaces, no beta/placeholder wording;
  * extensions (Notification Service, share, widgets): the Info.plist declares an NSExtension with a known point,
    and carries no usage string of its own.

Exit 1 on any error. `--root PATH` points at another checkout (the tests use it); `-v` prints the effective keys.
"""
import argparse
import plistlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# NSPrivacyAccessedAPIType -> valid reason codes (Apple, "Describing use of required reason API").
REASONS = {
    "NSPrivacyAccessedAPICategoryFileTimestamp": {"DDA9.1", "C617.1", "3B52.1", "0A2A.1"},
    "NSPrivacyAccessedAPICategorySystemBootTime": {"35F9.1", "8FFB.1", "3D61.1"},
    "NSPrivacyAccessedAPICategoryDiskSpace": {"85F4.1", "E174.1", "7D9E.1", "B728.1"},
    "NSPrivacyAccessedAPICategoryActiveKeyboards": {"3EC4.1", "54BD.1"},
    "NSPrivacyAccessedAPICategoryUserDefaults": {"CA92.1", "1C8F.1", "C56D.1", "AC6B.1"},
}
# What the code can show, per category (regex on Kotlin and Swift sources).
USE_PATTERNS = {
    "NSPrivacyAccessedAPICategoryUserDefaults": r"NSUserDefaults|UserDefaults",
    "NSPrivacyAccessedAPICategoryFileTimestamp": r"NSFileModificationDate|NSFileCreationDate|contentModificationDate|creationDateKey|fileModificationDate",
    "NSPrivacyAccessedAPICategorySystemBootTime": r"systemUptime|mach_absolute_time|kern\.boottime",
    "NSPrivacyAccessedAPICategoryDiskSpace": r"volumeAvailableCapacity|NSFileSystemFreeSize|NSURLVolume|systemFreeSize|statfs\b",
}
# Declared with no visible use in our sources: the Kotlin/Native runtime and Compose Multiplatform call these (JetBrains
# lists exactly these four for an iOS app). Re-check with `testflight.sh check` on a Release binary.
RUNTIME_DECLARED_OK = set(USE_PATTERNS)

# usage key -> (regex of the API in the code, human reason)
USAGE_API = {
    "NSMicrophoneUsageDescription": (r"AVAudioSessionCategoryPlayAndRecord|AVAudioSessionCategoryRecord|AVAudioRecorder|AVAudioEngine|requestRecordPermission", "records audio"),
    "NSCameraUsageDescription": (r"AVCaptureDevice|AVCaptureSession|UIImagePickerController|UIImagePickerControllerSourceType.*[Cc]amera", "uses the camera"),
    "NSLocationWhenInUseUsageDescription": (r"CLLocationManager", "reads the location"),
    "NSFaceIDUsageDescription": (r"LAContext|LocalAuthentication", "uses Face ID"),
}
GENERATED_KEYS = {  # generate-xcodeproj.rb field -> key
    "mic": "NSMicrophoneUsageDescription",
    "camera": "NSCameraUsageDescription",
    "location": "NSLocationWhenInUseUsageDescription",
}
LOCAL_NETWORK = "NSLocalNetworkUsageDescription"
# Keys that must never be present (no tracking, no keys that need a purpose we do not have).
FORBIDDEN_KEYS = {
    "NSUserTrackingUsageDescription", "NSContactsUsageDescription", "NSPhotoLibraryAddUsageDescription",
    "NSCalendarsUsageDescription", "NSRemindersUsageDescription", "NSBluetoothAlwaysUsageDescription",
    "NSSpeechRecognitionUsageDescription", "NSHealthShareUsageDescription", "NSMotionUsageDescription",
}
ATS_FORBIDDEN = {"NSAllowsArbitraryLoads", "NSAllowsArbitraryLoadsInWebContent", "NSAllowsArbitraryLoadsForMedia", "NSExceptionDomains"}
BG_ALLOWED = {"audio", "remote-notification"}
# Modes only one app may declare, each tied to the code that uses it. ERIFiles: `processing` for the BGProcessingTask that drains the
# queued uploads while the app is not on screen, `fetch` for the BGAppRefreshTask that checks for offered shares (spec 1016.4).
BG_PER_APP = {
    "ERIFiles": {
        "processing": (r"BGProcessingTask", "schedules a BGProcessingTask"),
        "fetch": (r"BGAppRefreshTask", "schedules a BGAppRefreshTask"),
    },
}
EXT_POINTS = {"com.apple.usernotifications.service", "com.apple.share-services", "com.apple.widgetkit-extension"}
PLACEHOLDER = re.compile(r"\b(todo|fixme|lorem|placeholder|xxx|beta|test(ing)?|tbd|coming soon)\b", re.I)

errors: list[str] = []
notes: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)


def load_plist(path: Path):
    try:
        with path.open("rb") as f:
            return plistlib.load(f)
    except Exception as e:  # noqa: BLE001 - any parse failure is the finding
        err(f"{path}: not a valid plist ({e})")
        return None


def parse_apps(rb: str) -> list[dict]:
    """Rows of the APPS table in generate-xcodeproj.rb: name, module, and the generated usage texts."""
    m = re.search(r"^APPS = \[(.*?)^\]\.freeze", rb, re.S | re.M)
    if not m:
        err("generate-xcodeproj.rb: APPS table not found")
        return []
    body = m.group(1)
    rows = re.split(r"(?=\{ name: ')", body)
    apps = []
    for row in rows:
        n = re.match(r"\{ name: '(\w+)'", row)
        if not n:
            continue
        row = re.sub(r"(?m)^\s*#.*$", "", row)  # comment lines between rows
        app = {"name": n.group(1), "push": not re.search(r"\bpush: false\b", row)}
        mod = re.search(r"module: '([\w-]+)'", row)
        app["module"] = mod.group(1) if mod else None
        disp = re.search(r"display: '([^']+)'", row)
        app["display"] = disp.group(1) if disp else n.group(1)
        for field in GENERATED_KEYS:
            f = re.search(rf"\b{field}: ('((?:[^'\\]|\\.)*)'|nil)", row)
            app[field] = f.group(2) if f and f.group(2) is not None else None
        apps.append(app)
    return apps


def gradle_deps(root: Path, module_dir: Path, seen: set[Path] | None = None) -> set[Path]:
    """module_dir plus every `project(":core:x")` it depends on, transitively."""
    seen = seen if seen is not None else set()
    if module_dir in seen or not module_dir.is_dir():
        return seen
    seen.add(module_dir)
    gradle = module_dir / "build.gradle.kts"
    if gradle.is_file():
        for dep in re.findall(r'project\(":([\w:-]+)"\)', gradle.read_text(encoding="utf-8")):
            gradle_deps(root, root / "apps/brain-android" / dep.replace(":", "/"), seen)
    return seen


def source_text(dirs: set[Path]) -> str:
    chunks = []
    for d in dirs:
        for sub in ("src/commonMain", "src/iosMain", "src/appleMain"):
            base = d / sub
            if base.is_dir():
                for p in base.rglob("*.kt"):
                    chunks.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(chunks)


def swift_text(root: Path, app: str) -> str:
    out = []
    for d in (root / "apps/brain-ios" / app, root / "apps/brain-ios/Shared"):
        if d.is_dir():
            for p in d.rglob("*.swift"):
                out.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(out)


def check_manifest(root: Path, all_code: str) -> None:
    path = root / "apps/brain-ios/Shared/PrivacyInfo.xcprivacy"
    if not path.is_file():
        err(f"{path}: privacy manifest missing")
        return
    d = load_plist(path)
    if d is None:
        return
    if d.get("NSPrivacyTracking") is not False:
        err("PrivacyInfo.xcprivacy: NSPrivacyTracking must be false (the apps never track)")
    if d.get("NSPrivacyTrackingDomains", []) != []:
        err("PrivacyInfo.xcprivacy: NSPrivacyTrackingDomains must be empty")
    if not isinstance(d.get("NSPrivacyCollectedDataTypes"), list):
        err("PrivacyInfo.xcprivacy: NSPrivacyCollectedDataTypes missing (an empty array is the honest value: the data goes to the person's own server)")
    declared: dict[str, list] = {}
    for item in d.get("NSPrivacyAccessedAPITypes", []):
        cat = item.get("NSPrivacyAccessedAPIType")
        reasons = item.get("NSPrivacyAccessedAPITypeReasons") or []
        if cat not in REASONS:
            err(f"PrivacyInfo.xcprivacy: unknown API category {cat!r}")
            continue
        if cat in declared:
            err(f"PrivacyInfo.xcprivacy: category {cat} declared twice")
        if not reasons:
            err(f"PrivacyInfo.xcprivacy: category {cat} has no reason code")
        for r in reasons:
            if r not in REASONS[cat]:
                err(f"PrivacyInfo.xcprivacy: reason {r!r} is not valid for {cat} (valid: {', '.join(sorted(REASONS[cat]))})")
        declared[cat] = reasons
    for cat, pat in USE_PATTERNS.items():
        if re.search(pat, all_code) and cat not in declared:
            err(f"PrivacyInfo.xcprivacy: the code uses a {cat} API but the manifest does not declare it")
    for cat in declared:
        if cat not in RUNTIME_DECLARED_OK and not re.search(USE_PATTERNS.get(cat, "$^"), all_code):
            err(f"PrivacyInfo.xcprivacy: {cat} is declared but nothing uses it")


def read_strings(path: Path) -> dict[str, str]:
    out = {}
    if path.is_file():
        for k, v in re.findall(r'^"([^"]+)"\s*=\s*"((?:[^"\\]|\\.)*)"\s*;', path.read_text(encoding="utf-8"), re.M):
            out[k] = v
    return out


def check_app(root: Path, app: dict, verbose: bool) -> None:
    name = app["name"]
    appdir = root / "apps/brain-ios" / name
    plist_path = appdir / "Info.plist"
    info = load_plist(plist_path) if plist_path.is_file() else None
    if info is None:
        if not plist_path.is_file():
            err(f"{plist_path}: missing")
        return
    eff = dict(info)  # effective keys
    for field, key in GENERATED_KEYS.items():
        if app[field]:
            if key in info and info[key] != app[field]:
                err(f"{name}: {key} differs between Info.plist and generate-xcodeproj.rb (one source, please)")
            eff[key] = app[field]
    eff[LOCAL_NETWORK] = f"{app['display']} connects to your ERI server on your home network."

    if eff.get("ITSAppUsesNonExemptEncryption") is not False:
        err(f"{name}: ITSAppUsesNonExemptEncryption must be false (only the OS's TLS and Keychain; see the checklist)")
    ats = eff.get("NSAppTransportSecurity") or {}
    for k in ATS_FORBIDDEN & set(ats):
        err(f"{name}: ATS key {k} is not allowed: plain http is limited to NSAllowsLocalNetworking (self-hosted server on the LAN/VPN)")
    if ats.get("NSAllowsLocalNetworking") is not True:
        err(f"{name}: NSAppTransportSecurity/NSAllowsLocalNetworking must be true (the server may sit on the LAN)")
    for k in FORBIDDEN_KEYS & set(eff):
        err(f"{name}: {k} is declared but no feature of the apps needs it")
    modes = set(eff.get("UIBackgroundModes") or [])
    for m in modes - BG_ALLOWED - BG_PER_APP.get(name, {}).keys():
        err(f"{name}: background mode {m!r} is not one the apps use (guideline 2.5.4)")

    dirs = gradle_deps(root, root / "apps/brain-android" / app["module"]) if app["module"] else set()
    code = source_text(dirs) + "\n" + swift_text(root, name)
    if not dirs:
        err(f"{name}: Gradle module {app['module']} not found")
    for key, (pat, why) in USAGE_API.items():
        used = re.search(pat, code) is not None
        if used and key not in eff:
            err(f"{name}: the code {why} but {key} is not declared (iOS would kill the app on first use)")
        if key in eff and not used:
            err(f"{name}: {key} is declared but nothing in the app's code {why}: remove the key (guideline 5.1.1)")
    # per-app modes: allowed only for the named app AND only while the code really uses the matching BackgroundTasks API
    for m, (pat, why) in BG_PER_APP.get(name, {}).items():
        if m in modes and not re.search(pat, code):
            err(f"{name}: background mode {m!r} is declared but nothing in the code {why} (guideline 2.5.4)")
    if "audio" in modes and not re.search(r"AVAudioSession", code):
        err(f"{name}: background mode audio without any AVAudioSession in the code (guideline 2.5.4)")
    if "remote-notification" in modes and not app["push"]:
        err(f"{name}: remote-notification background mode on an app generated with push: false")
    if app["push"] and "remote-notification" not in modes:
        notes.append(f"{name}: has push but no remote-notification background mode (silent pushes will not wake it)")

    # honesty of the texts + localisation
    en = read_strings(appdir / "en.lproj/InfoPlist.strings")
    it = read_strings(appdir / "it.lproj/InfoPlist.strings")
    for key in [k for k in eff if k.endswith("UsageDescription")]:
        text = eff[key]
        if len(text.split()) < 5:
            err(f"{name}: {key} is too short to explain the purpose ({text!r})")
        if PLACEHOLDER.search(text):
            err(f"{name}: {key} contains placeholder/beta wording ({text!r})")
        if key not in en:
            err(f"{name}: {key} has no string in en.lproj/InfoPlist.strings")
        if key not in it:
            err(f"{name}: {key} has no string in it.lproj/InfoPlist.strings")
        elif it[key] == text:
            err(f"{name}: {key} Italian string is identical to the English default")
    for key in set(en) | set(it):
        if key not in eff:
            err(f"{name}: InfoPlist.strings has {key} but the app does not declare it")
    if verbose:
        print(f"{name}: usage keys {sorted(k for k in eff if k.endswith('UsageDescription'))}, background {sorted(modes)}")


def check_extensions(root: Path) -> None:
    base = root / "apps/brain-ios"
    files = [base / "NotificationService/Info.plist"] + sorted((base / "ShareExtension").glob("Info-*.plist")) + sorted((base / "Widgets").glob("Info-*.plist"))
    for p in files:
        if not p.is_file():
            continue
        d = load_plist(p)
        if d is None:
            continue
        point = (d.get("NSExtension") or {}).get("NSExtensionPointIdentifier")
        if point not in EXT_POINTS:
            err(f"{p}: NSExtensionPointIdentifier {point!r} is not one of {sorted(EXT_POINTS)}")
        for k in d:
            if k.endswith("UsageDescription"):
                err(f"{p}: an extension must not carry {k} (the host app asks for the permission)")
        ats = d.get("NSAppTransportSecurity") or {}
        for k in ATS_FORBIDDEN & set(ats):
            err(f"{p}: ATS key {k} is not allowed")


META_PLACEHOLDER = re.compile(r"\b(lorem|placeholder|tbd|fixme|xxx|beta|coming soon|testflight)\b", re.I)
LIMITS = {"Name": 30, "Subtitle": 30, "Promotional text": 170, "Description": 4000, "Keywords": 100, "What's new": 4000}
META_LANGS = {"en", "it", "fr"}


def check_metadata(root: Path, apps: list[dict]) -> None:
    base = root / "docs/release/app-review/metadata"
    if not base.is_dir():
        return
    display = {a["name"].replace("ERI", "").lower(): a["display"] for a in apps}
    for d in sorted(p for p in base.iterdir() if p.is_dir()):
        if d.name not in display:
            err(f"{d}: no iOS app called {d.name!r} in generate-xcodeproj.rb")
            continue
        found = {f.stem for f in d.glob("*.md")}
        for missing in sorted(META_LANGS - found):
            err(f"{d}: metadata for language {missing!r} is missing")
        for f in sorted(d.glob("*.md")):
            text = f.read_text(encoding="utf-8")
            sections = {m.group(1).strip(): m.group(2).strip() for m in re.finditer(r"^## (.+?)\n(.*?)(?=^## |\Z)", text, re.S | re.M)}
            for key, limit in LIMITS.items():
                val = sections.get(key)
                if val is None:
                    err(f"{f}: section '{key}' is missing")
                elif not val:
                    err(f"{f}: section '{key}' is empty")
                elif len(val) > limit:
                    err(f"{f}: '{key}' is {len(val)} characters, the App Store allows {limit}")
            if sections.get("Name") and sections["Name"] != display[d.name]:
                err(f"{f}: Name {sections['Name']!r} differs from the app's display name {display[d.name]!r}")
            kw = sections.get("Keywords", "")
            if ", " in kw or kw != kw.strip(",") or len(set(kw.lower().split(","))) != len(kw.split(",")):
                err(f"{f}: keywords must be comma-separated without spaces, no duplicates (every character counts toward 100)")
            bad = META_PLACEHOLDER.search(text) or re.search(r"\bTODO\b", text)
            if bad:
                err(f"{f}: placeholder or beta wording ({bad.group(0)!r})")


def lint(root: Path, verbose: bool = False) -> tuple[list[str], list[str]]:
    errors.clear()
    notes.clear()
    ios = root / "apps/brain-ios"
    gen = ios / "generate-xcodeproj.rb"
    if not gen.is_file():
        err(f"{gen}: missing")
        return list(errors), list(notes)
    apps = parse_apps(gen.read_text(encoding="utf-8"))
    for p in sorted(ios.rglob("*.plist")) + sorted(ios.rglob("*.xcprivacy")):
        load_plist(p)
    all_dirs: set[Path] = set()
    for a in apps:
        if a["module"]:
            all_dirs |= gradle_deps(root, root / "apps/brain-android" / a["module"])
    all_code = source_text(all_dirs) + "\n" + "\n".join(swift_text(root, a["name"]) for a in apps)
    check_manifest(root, all_code)
    for a in apps:
        check_app(root, a, verbose)
    check_extensions(root)
    check_metadata(root, apps)
    return list(errors), list(notes)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    errs, nts = lint(a.root, a.verbose)
    for n in nts:
        print(f"note: {n}")
    for e in errs:
        print(f"ERROR: {e}")
    print(f"ios-appstore-lint: {len(errs)} error(s)")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
