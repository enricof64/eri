// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.sync

import java.io.File
import java.nio.file.Files
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ConflictsTest {
    private val tmp = Files.createTempDirectory("archive-conflicts").toFile()
    @AfterTest fun clean() { tmp.deleteRecursively() }
    private fun file(rel: String, text: String = "x", mtime: Long = 0): File = File(tmp, rel).also { it.parentFile.mkdirs(); it.writeText(text); if (mtime > 0) it.setLastModified(mtime) }

    @Test fun theConflictNameGivesTheOriginalBack() {
        assertEquals("plan.txt", Conflicts.originalName("plan (conflict alice-phone 2026-12-30).txt"))
        assertEquals("archive.tar.gz", Conflicts.originalName("archive.tar (conflict nova-mac 2026-12-30T10-00).gz"))
        assertEquals("notes", Conflicts.originalName("notes (conflict luna 2026-12-30)"))
        assertNull(Conflicts.originalName("plan (copy).txt"))
        assertNull(Conflicts.originalName("(conflict x).txt"))
        assertNull(Conflicts.originalName("plan.txt"))
    }

    @Test fun findsThemAtAnyLevelAndSkipsTheEnginesOwnFolder() {
        file("a (conflict alice-phone 2026-12-30).txt")
        file("sub/b (conflict alice-phone 2026-12-30).pdf")
        file(".eri-sync/c (conflict x y).txt")
        file("plain.txt")
        assertEquals(listOf("a.txt", "b.pdf"), Conflicts.find(tmp).map { it.originalName })
    }

    @Test fun keepAsFileNeverReplacesTheOriginal() {
        file("a.txt", "mine")
        val c = file("a (conflict alice-phone 2026-12-30).txt", "theirs")
        val kept = Conflicts.keepAsFile(Conflicts.find(tmp).single())!!
        assertEquals("a (2).txt", kept.name)
        assertEquals("mine", File(tmp, "a.txt").readText())
        assertEquals("theirs", kept.readText())
        assertFalse(c.exists())
    }

    @Test fun aLargeNewFileOnAMeteredNetworkWaitsOnlyWhenTheRuleIsOn() {
        val big = SyncRules.LARGE_BYTES
        val on = SyncSettings(wifiOnly = false, largeFilesOnWifi = true)
        assertEquals(RunDecision.WAIT_LARGE, SyncRules.mayRun(on, unmetered = false, connected = true, charging = false, batteryLow = false, largeFilePending = true))
        assertEquals(RunDecision.RUN, SyncRules.mayRun(on, unmetered = true, connected = true, charging = false, batteryLow = false, largeFilePending = true))
        assertEquals(RunDecision.RUN, SyncRules.mayRun(on, unmetered = false, connected = true, charging = false, batteryLow = false, largeFilePending = false))
        assertEquals(RunDecision.RUN, SyncRules.mayRun(on.copy(largeFilesOnWifi = false), false, true, false, false, largeFilePending = true))
        assertTrue(big > 0)
    }

    @Test fun largeSinceLooksOnlyAtNewBigFiles() {
        val f = file("big.bin", "x".repeat(10), mtime = 5_000)
        assertTrue(SyncPaths.hasLargeSince(tmp, threshold = 10, sinceMs = 1_000))
        assertFalse(SyncPaths.hasLargeSince(tmp, threshold = 11, sinceMs = 1_000))
        assertFalse(SyncPaths.hasLargeSince(tmp, threshold = 10, sinceMs = 9_000))
        assertTrue(f.exists())
    }

    @Test fun theSettingsKeepTheLargeFileRule() {
        val prefs = object : SyncPrefs { val m = HashMap<String, String?>(); override fun get(key: String) = m[key]; override fun put(key: String, value: String?) { m[key] = value } }
        val store = SyncStore(prefs)
        assertTrue(store.settings().largeFilesOnWifi)
        store.saveSettings(SyncSettings(wifiOnly = false, chargingOnly = true, largeFilesOnWifi = false))
        assertEquals(SyncSettings(false, true, false), store.settings())
    }
}
