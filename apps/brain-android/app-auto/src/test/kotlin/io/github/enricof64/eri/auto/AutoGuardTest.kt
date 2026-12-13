// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.auto

import io.github.enricof64.eri.auto.car.CarQuick
import io.github.enricof64.eri.shared.assist.car.CarPhoneTools
import io.github.enricof64.eri.shared.device.DevicePermission
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * ERI Auto is made for Google Play: it must never ask for what Play restricts (SMS, call log,
 * notification access) nor for more than the car call needs. These guards read the manifest as
 * text (the Gradle test working directory is the module), so a permission added by mistake
 * fails here, not in a Play review weeks later.
 */
class AutoGuardTest {
    private val manifest = File("src/main/AndroidManifest.xml").readText()
    private val permissions = Regex("""<uses-permission android:name="([^"]+)"""").findAll(manifest).map { it.groupValues[1] }.toSet()

    @Test fun onlyTheBareMinimumIsRequested() {
        assertEquals(
            setOf(
                "android.permission.INTERNET",
                "android.permission.ACCESS_NETWORK_STATE",
                "android.permission.RECORD_AUDIO",
                "android.permission.MODIFY_AUDIO_SETTINGS",
                "android.permission.CALL_PHONE",
                "android.permission.READ_CONTACTS",
            ),
            permissions,
        )
    }

    @Test fun nothingThatPlayRestrictsIsInTheManifest() {
        for (word in listOf("SMS", "MMS", "CALL_LOG", "NOTIFICATION_LISTENER", "CALENDAR", "LOCATION", "READ_PHONE", "SYSTEM_ALERT_WINDOW", "QUERY_ALL_PACKAGES")) {
            assertFalse(word in manifest.replace(Regex("<!--.*?-->", RegexOption.DOT_MATCHES_ALL), ""), "the manifest mentions $word")
        }
    }

    @Test fun theCarAppIsDeclaredWithTheIotCategory() {
        assertTrue(".car.AutoCarAppService" in manifest)
        assertTrue("androidx.car.app.category.IOT" in manifest)
        assertTrue("com.google.android.gms.car.application" in manifest)
    }

    @Test fun thePhonePageListsOnlyWhatTheManifestHolds() {
        assertEquals(listOf(DevicePermission.PHONE, DevicePermission.CONTACTS), AutoSetup.PERMISSIONS)
        assertTrue(CarPhoneTools.PERMISSIONS.containsAll(AutoSetup.PERMISSIONS))
    }

    @Test fun theQuickRowsNeedNoRestrictedAccess() {
        // «Leggi i messaggi» needs the notification access: not offered here
        assertEquals(setOf("HOME", "MUSIC"), CarQuick.entries.map { it.name }.toSet())
    }

    @Test fun italianAndEnglishHaveTheSameStrings() {
        fun keys(path: String) = Regex("""<string name="([^"]+)"""").findAll(File(path).readText()).map { it.groupValues[1] }.toSet()
        assertEquals(keys("src/main/res/values/strings.xml"), keys("src/main/res/values-it/strings.xml"))
    }
}
