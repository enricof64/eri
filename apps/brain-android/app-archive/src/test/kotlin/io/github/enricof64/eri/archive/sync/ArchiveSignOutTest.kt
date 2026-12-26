// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.sync

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ArchiveSignOutTest {
    private class MemPrefs : SyncPrefs {
        val m = HashMap<String, String>()
        override fun get(key: String) = m[key]
        override fun put(key: String, value: String?) { if (value == null) m.remove(key) else m[key] = value }
    }

    private fun tmp(): File = File.createTempFile("signout", "").let { it.delete(); it.mkdirs(); it }

    private fun paired(profile: String) = SyncFolder("/storage/emulated/0/Download", "space-1", "device-1", profile, "Phone", "/state")

    @Test fun fetchedCopiesAndThePairingGoAndTheSyncedFilesStay() {
        val cache = tmp(); val synced = tmp()
        File(cache, "server-downloads").mkdirs(); File(cache, "server-downloads/a-report.pdf").writeText("x")
        File(synced, "mine.txt").writeText("keep")
        val store = SyncStore(MemPrefs()).also { it.save(paired("p1"), adopt = false) }
        var cancelled = 0
        ArchiveSignOut(cache, store) { cancelled++ }.wipe("p1")
        assertFalse(File(cache, "server-downloads").exists())
        assertNull(store.folder())
        assertEquals(1, cancelled)
        assertTrue(File(synced, "mine.txt").exists())
    }

    @Test fun thePairingOfAnotherProfileIsKept() {
        val cache = tmp()
        val store = SyncStore(MemPrefs()).also { it.save(paired("p2"), adopt = false) }
        var cancelled = 0
        ArchiveSignOut(cache, store) { cancelled++ }.wipe("p1")
        assertNotNull(store.folder())
        assertEquals(0, cancelled)
    }
}
