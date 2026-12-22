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
        val c = FinanceContainer(RuntimeEnvironment.getApplication())
        c.cacheFor("p-1").put("p-1|status?", io.github.enricof64.eri.finance.CachedPayload("{}", 1))
        val f = File(RuntimeEnvironment.getApplication().noBackupFilesDir, "finance/p-1.db")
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
}
