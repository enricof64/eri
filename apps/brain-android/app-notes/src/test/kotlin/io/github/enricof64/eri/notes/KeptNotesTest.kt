// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.account.KeptNotes
import io.github.enricof64.eri.shared.profile.Profile
import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

// "Log out → keep them on this phone": the notes come back only to the same account.
class KeptNotesTest {
    private val dir: File = Files.createTempDirectory("kept-notes").toFile()
    private val kept = KeptNotes(dir)

    private fun db(name: String, text: String = "unsynced"): File =
        File(dir, "$name.db").also { it.writeText(text); File(it.path + "-wal").writeText("wal") }

    private val alice = Profile("old-id", "Alice", serverUrl = "https://brain.example", userId = "alice")

    @Test fun sameAccountAdoptsTheKeptDatabase() {
        kept.keep(alice, db("old-id"))
        val target = File(dir, "new-id.db")
        assertTrue(kept.adopt(alice.copy(id = "new-id", serverUrl = "https://BRAIN.example/"), target))
        assertEquals("unsynced", target.readText())
        assertTrue(File(target.path + "-wal").exists())
        assertFalse(File(dir, "old-id.db").exists())
        // Adopted once: not twice.
        assertFalse(kept.adopt(alice.copy(id = "third"), File(dir, "third.db")))
    }

    @Test fun anotherUserNeverGetsThem() {
        kept.keep(alice, db("old-id"))
        val bob = Profile("bob-id", "Bob", serverUrl = "https://brain.example", userId = "bob")
        assertFalse(kept.adopt(bob, File(dir, "bob-id.db")))
        assertTrue(File(dir, "old-id.db").exists())
    }

    @Test fun anExistingDatabaseIsNeverOverwritten() {
        kept.keep(alice, db("old-id", "kept"))
        val target = db("new-id", "current")
        assertFalse(kept.adopt(alice.copy(id = "new-id"), target))
        assertEquals("current", target.readText())
        assertTrue(kept.isKept(File(dir, "old-id.db")))
    }

    @Test fun deleteRemovesSideFilesToo() {
        val f = db("gone")
        KeptNotes.deleteDatabase(f)
        assertFalse(f.exists()); assertFalse(File(f.path + "-wal").exists())
    }
}
