# SPDX-License-Identifier: MPL-2.0
"""iOS QA 2026-12-28: no notification question on a cold first start, and the apps run on iPad."""
import re
from pathlib import Path

IOS = Path(__file__).resolve().parents[1] / "apps/brain-ios"


def test_launch_never_asks_for_notification_permission():
    src = (IOS / "Shared/EriPush.swift").read_text()
    launch = src[src.index("didFinishLaunchingWithOptions"):src.index("private var permissionObserver")]
    assert "requestAuthorization" not in launch, "the system question belongs after the explanation, not at launch"
    # the only call sits behind the explanation alert
    assert src.count("requestAuthorization(") == 1
    assert src.index("UIAlertController(") < src.index("requestAuthorization(")
    assert "explainedKey" in src  # asked once per install


def test_kotlin_rings_the_doorbell_only_with_a_profile():
    kt = next((IOS.parent / "brain-android/core/network/src/iosMain").rglob("IosApns.kt")).read_text()
    assert "profiles.state.first { it.active != null }" in kt
    assert "ERIPushRequestPermission" in kt


def test_generator_and_committed_project_target_iphone_and_ipad():
    gen = (IOS / "generate-xcodeproj.rb").read_text()
    assert "TARGETED_DEVICE_FAMILY'] = '1'" not in gen
    assert gen.count("TARGETED_DEVICE_FAMILY'] = '1,2'") >= 4
    assert "UISupportedInterfaceOrientations_iPad" in gen
    pbx = (IOS / "ERIChat.xcodeproj/project.pbxproj").read_text()
    assert not re.search(r"TARGETED_DEVICE_FAMILY = 1;", pbx)
    assert 'TARGETED_DEVICE_FAMILY = "1,2";' in pbx
    assert "UISupportedInterfaceOrientations_iPad" in pbx
