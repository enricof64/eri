// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ShellTest {
    private fun tmp(): File = Files.createTempDirectory("eri-desktop-files").toFile()

    @Test
    fun theTokenNeverAppearsInACommandLine() {
        val all = SyncCommands.init("/d", "http://h:1", "docs", "/tmp/tok", "mac", true) + SyncCommands.watch("/d") +
            SyncCommands.once("/d", MassAnswer.Confirm("3f9c0a1b2d4e5f60")) + SyncCommands.status("/d") + SyncCommands.release("/d", "a.txt")
        assertFalse(all.any { it.startsWith("erif_") })
        assertTrue("--token-file" in SyncCommands.init("/d", "u", "s", "/tmp/tok", "m", false))
        assertTrue("--adopt" in SyncCommands.init("/d", "u", "s", "/tmp/tok", "m", true))
        assertFalse("--adopt" in SyncCommands.init("/d", "u", "s", "/tmp/tok", "m", false))
        assertTrue(SyncCommands.init("/d", "u", "s", "/t", "m", false, "/ca.pem").zipWithNext().contains("--ca-file" to "/ca.pem"))
    }

    @Test
    fun theStatusFileOfTheEngineIsReadAndNewFieldsAreIgnored() {
        val s = SyncStatus.parse(
            """{"version":1,"state":"offline","updated":10,"last_in_step":5,"space":"docs","device":"mac","rounds":2,
               "quarantined":[{"path":"a.txt","why":"unknown_outcome"}],"blocked":[],"pending_ops":1,"parked":0,"message":null,"future":"x"}""",
        )
        assertEquals("offline", s.state)
        assertEquals(5L, s.lastInStep)
        assertEquals("a.txt", s.quarantined.single().path)
        assertTrue(s.needsAttention, "a file waiting for a person needs attention")
        assertEquals("never", SyncStatus.parse("not json").state)
        assertFalse(SyncStatus(state = "idle").needsAttention)
        assertTrue(SyncStatus(state = "needs_confirmation").needsAttention)
    }

    @Test
    fun aStatusIsFreshOnlyWhileTheEngineKeepsWritingIt() {
        assertTrue(SyncStatus(updated = 1000).fresh(1050))
        assertFalse(SyncStatus(updated = 1000).fresh(1200))
        assertFalse(SyncStatus().fresh(5), "a folder never seen has no news")
    }

    @Test
    fun theRegistryKeepsTheListAndRemovingNeverTouchesTheFolder() {
        val d = tmp()
        val folder = File(d, "My Docs").apply { mkdirs() }
        File(folder, "keep.txt").writeText("mine")
        val reg = SyncRegistry(File(d, "folders.json"))
        assertTrue(reg.load().isEmpty())
        reg.add(SyncFolder(folder.path, "docs", "http://h:1"))
        reg.add(SyncFolder(folder.path, "docs", "http://h:2")) // the same folder again replaces its entry
        assertEquals(listOf("http://h:2"), reg.load().map { it.url })
        val engine = SyncEngine(reg) { null }
        engine.remove(folder.path)
        assertTrue(reg.load().isEmpty())
        assertEquals("mine", File(folder, "keep.txt").readText())
        d.deleteRecursively()
    }

    @Test
    fun theConfigIsPrivateAndOnlyAWholeOneIsUsed() {
        val d = tmp()
        val store = ConfigStore(AppDirs(d))
        assertNull(store.load())
        store.save(MacConfig("http://h:1", null, "erif_abc"))
        assertEquals("erif_abc", store.load()?.token)
        val perms = Files.getPosixFilePermissions(AppDirs(d).config.toPath())
        assertEquals("rw-------", java.nio.file.attribute.PosixFilePermissions.toString(perms))
        store.save(MacConfig("http://h:1", null, ""))
        assertNull(store.load(), "no token, no account")
        store.clear()
        d.deleteRecursively()
    }

    @Test
    fun theEngineIsFoundFromTheEnvironmentOrNotAtAll() {
        val d = tmp()
        val reg = SyncRegistry(File(d, "f.json"))
        assertFalse(SyncEngine(reg) { null }.available)
        val bin = File(d, "eri-sync").apply { writeText("#!/bin/sh\nexit 0\n"); setExecutable(true) }
        assertTrue(SyncEngine(reg) { bin }.available)
        d.deleteRecursively()
    }

    @Test
    fun theBlockerSaysWhyFoldersCannotBeKeptInStepYet() {
        val d = tmp()
        val t = MacTexts.ENGLISH
        val bin = File(d, "eri-sync").apply { writeText("#!/bin/sh\n"); setExecutable(true) }
        val ok = SyncEngine(SyncRegistry(File(d, "f.json"))) { bin }
        assertNull(syncBlocker(MacConfig("https://h:1", null, "erif_x"), t, ok))
        assertNull(syncBlocker(MacConfig("https://h", null, "erif_x"), t, ok), "https is fine now")
        assertEquals(t.needsDeviceToken, syncBlocker(MacConfig("https://h:1", null, "eri-token"), t, ok))
        assertEquals(t.engineMissing, syncBlocker(MacConfig("https://h:1", null, "erif_x"), t, SyncEngine(SyncRegistry(File(d, "g.json"))) { null }))
        assertEquals(t.demoNoSync, syncBlocker(null, t, ok))
        assertNotNull(MacTexts.forLocale(java.util.Locale.ITALY).title)
        d.deleteRecursively()
    }
}
