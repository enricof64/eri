// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.trash

import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Invented file names; a temporary folder; a clock the test moves by hand. */
class AppTrashTest {
    private val day = 24L * 60 * 60 * 1000
    private var now = 1_000_000_000L
    private val tmp: File = Files.createTempDirectory("eri-trash-test").toFile()
    private val docs = File(tmp, "Documents").apply { mkdirs() }
    private val trash = AppTrash(File(tmp, "trash"), { now })

    private fun file(name: String, text: String = "hello", dir: File = docs) = File(dir, name).apply { writeText(text) }

    @Test fun movingInKeepsTheFileAside30DaysAndTakesItOutOfItsFolder() {
        val f = file("invoice-alice.pdf")
        val item = assertNotNull(trash.moveIn(f))
        assertFalse(f.exists())
        assertEquals("invoice-alice.pdf", item.name)
        assertEquals(5, item.size)
        assertEquals(item.trashedAt + 30 * day, item.expiresAt)
        assertEquals(listOf(item), trash.list())
        assertEquals(30, trash.daysLeft(item))
        now += 10 * day + 1
        assertEquals(20, trash.daysLeft(item))
    }

    @Test fun restoreReturnsItToWhereItWasAndNeverOverwrites() {
        val f = file("ticket-bob.pdf", "first")
        val id = assertNotNull(trash.moveIn(f)).id
        val back = assertNotNull(trash.restore(id))
        assertEquals(f.absolutePath, back.absolutePath)
        assertEquals("first", back.readText())
        assertTrue(trash.list().isEmpty())
        // a new file took the name meanwhile: the restored one is renamed, the new one is untouched
        val id2 = assertNotNull(trash.moveIn(f)).id
        file("ticket-bob.pdf", "second")
        val again = assertNotNull(trash.restore(id2))
        assertEquals("ticket-bob (restored).pdf", again.name)
        assertEquals("first", again.readText())
        assertEquals("second", f.readText())
    }

    @Test fun aFolderGoesAndComesBackWithItsContents() {
        val d = File(docs, "photos").apply { mkdirs() }
        file("a.jpg", "12345", d)
        File(d, "sub").mkdirs()
        file("b.jpg", "123", File(d, "sub"))
        val item = assertNotNull(trash.moveIn(d))
        assertTrue(item.isFolder)
        assertEquals(8, item.size)
        assertFalse(d.exists())
        assertNotNull(trash.restore(item.id))
        assertEquals("123", File(d, "sub/b.jpg").readText())
    }

    @Test fun restoreRecreatesAMissingParentFolder() {
        val d = File(docs, "gone").apply { mkdirs() }
        val item = assertNotNull(trash.moveIn(file("x.txt", dir = d)))
        d.deleteRecursively()
        assertEquals(d.absolutePath, assertNotNull(trash.restore(item.id)).parentFile.absolutePath)
    }

    @Test fun afterThirtyDaysTheNextPurgeRemovesItForGood() {
        val old = assertNotNull(trash.moveIn(file("old.txt")))
        now += 29 * day
        val young = assertNotNull(trash.moveIn(file("young.txt")))
        assertEquals(0, trash.purgeExpired())
        now += 1 * day // old is exactly 30 days old
        assertEquals(1, trash.purgeExpired())
        assertEquals(listOf(young.id), trash.list().map { it.id })
        assertNull(trash.restore(old.id))
    }

    @Test fun deleteForeverEmptyAndUnknownIds() {
        val a = assertNotNull(trash.moveIn(file("a.txt")))
        now += 1
        assertNotNull(trash.moveIn(file("b.txt")))
        assertEquals(listOf("b.txt", "a.txt"), trash.list().map { it.name }, "newest first")
        assertTrue(trash.deleteForever(a.id))
        assertFalse(trash.deleteForever(a.id))
        assertFalse(trash.deleteForever("../.."), "an id is digits and dashes, never a path")
        assertNull(trash.restore("../x"))
        assertEquals(1, trash.empty())
        assertTrue(trash.list().isEmpty())
    }

    @Test fun aMissingFileOrTheTrashItselfIsRefused() {
        assertNull(trash.moveIn(File(docs, "nothing.txt")))
        file("keep.txt")
        assertNotNull(trash.moveIn(File(docs, "keep.txt")))
        assertNull(trash.moveIn(File(tmp, "trash")), "the trash cannot be moved into itself")
        assertNull(trash.moveIn(tmp), "nor can a folder that contains it")
    }

    @Test fun twoMovesAtTheSameMillisecondKeepTwoItems() {
        assertNotNull(trash.moveIn(file("one.txt")))
        assertNotNull(trash.moveIn(file("two.txt")))
        assertEquals(2, trash.list().size)
    }

    @Test fun dataWithoutANoteIsKeptAndAnEmptyShellIsSwept() {
        val root = File(tmp, "trash").apply { mkdirs() }
        val orphan = File(root, "1-0").apply { mkdirs() }.also { File(it, "data").writeText("bytes of Nova") }
        val shell = File(root, "2-0").apply { mkdirs() }
        orphan.setLastModified(now - 3 * day); shell.setLastModified(now - 3 * day)
        assertEquals(1, trash.purgeExpired())
        assertTrue(File(orphan, "data").exists(), "the bytes are the person's: not deleted for a missing note")
        assertFalse(shell.exists())
    }

    @Test fun theNoteIsWrittenBeforeTheFileMoves() {
        val f = file("late-luna.txt")
        var seen = false
        val t = AppTrash(File(tmp, "trash3"), { 5L }, 30, { from, to -> seen = File(to.parentFile, "meta").exists(); from.renameTo(to) }, { it.delete() })
        assertNotNull(t.moveIn(f))
        assertTrue(seen)
    }

    private fun crossVolume(remove: (File) -> Boolean) = AppTrash(File(tmp, "trash2"), { 1_000L }, 30, { _, _ -> false }, remove)

    @Test fun crossVolumeMoveInRemovesTheOriginalAfterAWholeCopy() {
        val f = file("x.txt", "keep me")
        val t = crossVolume { it.delete() }
        val item = assertNotNull(t.moveIn(f))
        assertFalse(f.exists())
        assertEquals("keep me", File(File(tmp, "trash2"), "${item.id}/data").readText())
    }

    @Test fun aRemovalFailingHalfWayKeepsTheCopyInTheTrash() {
        val d = File(docs, "folder").apply { mkdirs() }
        File(d, "a.txt").writeText("aaaa"); File(d, "b.txt").writeText("bbbb")
        val t = crossVolume { File(it, "a.txt").delete(); false }
        val item = assertNotNull(t.moveIn(d), "the copy is whole: it is in the trash, not deleted")
        val data = File(File(tmp, "trash2"), "${item.id}/data")
        assertEquals("aaaa", File(data, "a.txt").readText())
        assertEquals("bbbb", File(data, "b.txt").readText())
        assertEquals(1, t.list().size)
    }

    @Test fun aRemovalFailingBeforeTouchingAnythingLeavesOnlyTheOriginal() {
        val f = file("y.txt", "stay")
        val t = crossVolume { false }
        assertNull(t.moveIn(f))
        assertEquals("stay", f.readText())
        assertTrue(t.list().isEmpty())
    }
}
