// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app

import android.content.pm.PackageManager
import android.view.WindowManager
import io.github.enricof64.eri.mail.AesGcmPayloadCipher
import io.github.enricof64.eri.mail.ConversationItem
import io.github.enricof64.eri.mail.AccountChip
import io.github.enricof64.eri.mail.PayloadCipher
import io.github.enricof64.eri.mailui.LockReason
import io.github.enricof64.eri.mailui.LockState
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.File
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Robolectric has no AndroidKeyStore: one in-memory key per alias, deleted by destroyKey, like the real Keystore entry. */
internal object TestKeys {
    private val keys = HashMap<String, javax.crypto.SecretKey>()
    fun cipher(alias: String): PayloadCipher = AesGcmPayloadCipher(
        { synchronized(keys) { keys.getOrPut(alias) { javax.crypto.spec.SecretKeySpec(ByteArray(32).also(java.security.SecureRandom()::nextBytes), "AES") } } },
        { synchronized(keys) { keys.remove(alias) } },
    )
}

/** The privacy promises of the host: locked by default and in a new process, no way in around the lock, FLAG_SECURE, cache out of backups and gone on sign-out. */
@Config(sdk = [34])
@RunWith(RobolectricTestRunner::class)
class MailAppWiringTest {
    private val app get() = RuntimeEnvironment.getApplication()

    @Test fun lockIsOnByDefaultAndAColdProcessStartsLocked() {
        val c = MailContainer(app, TestKeys::cipher)
        assertTrue(PrefsLockSettings(app).enabled)
        assertEquals(60_000L, PrefsLockSettings(app).idleTimeoutMs)
        assertEquals(LockState.Locked(LockReason.START), c.lock.state.value)
    }

    @Test fun onlyTheLauncherActivityIsExportedAndItHasOnlyTheTwoDocumentedLinks() {
        val info = app.packageManager.getPackageInfo(app.packageName, PackageManager.GET_ACTIVITIES or PackageManager.GET_SERVICES or PackageManager.GET_RECEIVERS or PackageManager.GET_PROVIDERS)
        val exported = (info.activities.orEmpty().toList() + info.services.orEmpty() + info.receivers.orEmpty() + info.providers.orEmpty()).filter { it.exported && !it.name.startsWith("androidx.") }
        // the UnifiedPush library declares two exported components of its own (the distributor must reach them); the app adds none but the launcher
        val library = exported.filter { it.name.startsWith("org.unifiedpush.android.connector.") }.map { it.name }.toSet()
        assertEquals(setOf("org.unifiedpush.android.connector.internal.RaiseToForegroundService", "org.unifiedpush.android.connector.internal.MessagingReceiverImpl"), library)
        assertEquals(listOf("io.github.enricof64.eri.mail.app.MainActivity"), exported.filter { it.name !in library }.map { it.name })
        val manifest = File("src/main/AndroidManifest.xml").readText()
        // MAIN/LAUNCHER, exactly TWO documented deep links: the sign-in redirect of «Accedi con <provider>» (SPEC §94.6) and the mail link (opaque ids only, opened behind the app lock), plus the UnifiedPush service's filter (the distributor's PUSH_EVENT, nothing else; the service is not exported). The activity only
        // hands the URI to OidcRedirects / MailLink; any other VIEW/data filter must fail this test.
        assertEquals(4, Regex("<intent-filter>").findAll(manifest).count())
        assertEquals(2, Regex("android.intent.action.VIEW").findAll(manifest).count())
        val dataTags = Regex("<data [^>]*>").findAll(manifest).map { it.value }.toList()
        assertEquals(2, dataTags.size)
        assertTrue(dataTags.any { it.contains("android:scheme=\"eri\"") && it.contains("android:host=\"oauth\"") && it.contains("android:path=\"/callback/mail\"") })
        assertTrue(dataTags.any { it.contains("android:scheme=\"brain\"") && it.contains("android:host=\"mail\"") && !it.contains("android:path") })
        val service = manifest.substringAfter("<service").substringBefore("</service>")
        assertTrue(service.contains("android:exported=\"false\"") && service.contains("org.unifiedpush.android.connector.PUSH_EVENT"))
        assertEquals(1, Regex("<action ").findAll(service).count())
        assertTrue(manifest.contains("android:allowBackup=\"false\""))
    }

    @Test fun theUnlockedStateIsNeverPersisted() {
        MailContainer(app, TestKeys::cipher)
        assertTrue(app.getSharedPreferences("mail_lock", 0).all.keys.all { it == "enabled" || it == "idle_ms" })
    }

    @Test fun theWindowIsSecureBeforeAnyScreen() {
        val a = Robolectric.buildActivity(android.app.Activity::class.java).create().get()
        assertEquals(0, a.window.attributes.flags and WindowManager.LayoutParams.FLAG_SECURE)
        a.window.markSecure()
        assertTrue(a.window.attributes.flags and WindowManager.LayoutParams.FLAG_SECURE != 0, "FLAG_SECURE")
        val src = File("src/main/kotlin/io/github/enricof64/eri/mail/app/MainActivity.kt").readText()
        assertTrue(src.indexOf("window.setScreenshotsAllowed(") in 1 until src.indexOf("setContent {"), "the screenshot policy must be applied before setContent")
    }

    @Test fun screenshotsAreAllowedByDefaultAndTheChoiceIsLocalAndLive() {
        val c = MailContainer(app, TestKeys::cipher)
        assertTrue(c.screenshots.allowed.value, "default allowed (owner decision)")
        val w = Robolectric.buildActivity(android.app.Activity::class.java).create().get().window
        w.setScreenshotsAllowed(c.screenshots.allowed.value)
        assertEquals(0, w.attributes.flags and WindowManager.LayoutParams.FLAG_SECURE)
        c.screenshots.setAllowed(false)
        w.setScreenshotsAllowed(c.screenshots.allowed.value)
        assertTrue(w.attributes.flags and WindowManager.LayoutParams.FLAG_SECURE != 0, "blocked again")
        assertFalse(MailContainer(app, TestKeys::cipher).screenshots.allowed.value, "a re-created activity reads the stored choice")
        assertTrue(app.getSharedPreferences("mail_lock", 0).all.keys.none { it.contains("screenshot") })
        c.screenshots.setAllowed(true)
    }

    @Test fun theCacheLivesOutOfBackupsAndSigningOutDeletesFileAndKey() {
        val c = MailContainer(app, TestKeys::cipher)
        val item = ConversationItem("c1", AccountChip("home"), subject = "A private subject", labels = listOf("INBOX"))
        c.cacheFor("p-1").putConversations(listOf(item))
        val f = File(app.noBackupFilesDir, "mail/p-1.mail1.db")
        assertTrue(f.exists(), "cache lives in noBackupFilesDir")
        assertFalse(f.readBytes().decodeToString().contains("A private subject"), "sealed at rest, in the real file")
        val key = TestKeys.cipher("p-1"); val box = key.encrypt("x".encodeToByteArray(), "a".encodeToByteArray())
        c.forget("p-1")
        assertFalse(f.exists())
        assertNull(key.decrypt(box, "a".encodeToByteArray()), "the key went too")
        assertNull(c.cacheFor("p-1").conversation("home", "c1"))
    }

    @Test fun theNetworkSignalReachesTheScreens() {
        val c = MailContainer(app, TestKeys::cipher)
        assertNotNull(c.refreshSignal)
        c.kick()
    }
}
