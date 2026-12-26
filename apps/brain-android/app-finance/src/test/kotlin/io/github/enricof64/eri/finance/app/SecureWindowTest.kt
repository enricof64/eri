// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance.app

import android.view.WindowManager
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.File
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

// sdk 34 like :core:store: the CI runs JDK 17 and Robolectric's sdk 36 needs 21
/** Robolectric has no AndroidKeyStore: one in-memory key per alias, deleted by destroyKey, like the real Keystore entry. */
internal object TestKeys {
    private val keys = HashMap<String, javax.crypto.SecretKey>()
    fun cipher(alias: String): io.github.enricof64.eri.finance.PayloadCipher = io.github.enricof64.eri.finance.AesGcmPayloadCipher(
        { synchronized(keys) { keys.getOrPut(alias) { javax.crypto.spec.SecretKeySpec(ByteArray(32).also(java.security.SecureRandom()::nextBytes), "AES") } } },
        { synchronized(keys) { keys.remove(alias) } },
    )
}

@Config(sdk = [34])
@RunWith(RobolectricTestRunner::class)
class SecureWindowTest {
    @Test
    fun theWindowIsSecureBeforeAnyScreen() {
        val a = Robolectric.buildActivity(android.app.Activity::class.java).create().get()
        assertEquals(0, a.window.attributes.flags and WindowManager.LayoutParams.FLAG_SECURE)
        a.window.markSecure()
        assertTrue(a.window.attributes.flags and WindowManager.LayoutParams.FLAG_SECURE != 0, "FLAG_SECURE")
    }

    @Test
    fun signingOutDeletesTheCacheFile() {
        val c = FinanceContainer(RuntimeEnvironment.getApplication(), TestKeys::cipher)
        c.cacheFor("p-1").put("p-1|status?", io.github.enricof64.eri.finance.CachedPayload("{}", 1))
        val f = File(RuntimeEnvironment.getApplication().noBackupFilesDir, "finance/p-1.v2.db")
        assertTrue(f.exists(), "cache lives in noBackupFilesDir")
        c.forget("p-1")
        assertFalse(f.exists())
        assertEquals(null, c.cacheFor("p-1").get("p-1|status?"))
    }

    @Test
    fun theActivityMarksTheWindowBeforeSetContent() {
        val src = File("src/main/kotlin/io/github/enricof64/eri/finance/app/MainActivity.kt").readText()
        val secure = src.indexOf("window.markSecure()")
        assertTrue(secure > 0 && secure < src.indexOf("setContent {"), "markSecure must come before setContent")
    }

    @Test
    fun legacyPlaintextCacheFilesAreDeletedAtStartup() {
        val dir = File(RuntimeEnvironment.getApplication().noBackupFilesDir, "finance").also { it.mkdirs() }
        val old = listOf("p-9.db", "p-9.db-wal", "p-9.db-journal").map { File(dir, it).also { f -> f.writeText("plain") } }
        val keep = File(dir, "p-8.v2.db").also { it.writeText("x") }
        FinanceContainer(RuntimeEnvironment.getApplication(), TestKeys::cipher)
        assertTrue(old.none { it.exists() }, "v1 files held the figures in clear")
        assertTrue(keep.exists(), "a v2 file stays")
    }

    @Test
    fun signingOutDestroysTheKeyToo() {
        val c = FinanceContainer(RuntimeEnvironment.getApplication(), TestKeys::cipher)
        val key = TestKeys.cipher("p-2")
        val box = key.encrypt("{}".encodeToByteArray(), "a".encodeToByteArray())
        c.cacheFor("p-2"); c.forget("p-2") // the container destroys the key through its own cipher of the same slug
        assertEquals(null, key.decrypt(box, "a".encodeToByteArray()), "the old key is gone: a new one is made, the old box is unreadable")
    }
}
