// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/** [WriteController] over the [FakeBackend] (invented data: Alice's space). */
class WriteControllerTest {
    private val fake = FakeBackend()
    private var n = 0
    private fun ctl(b: FilesBackend = fake) = WriteController(b, "alice", { "0190c0de-0000-4000-8000-" + (++n).toString().padStart(12, '0') }, { 1_800_000_000L })

    private suspend fun listed(path: String): List<FileItem> {
        var parent: String? = null
        for (part in FilePath.split(path)) parent = fake.listFolder("alice", parent).items.first { it.name == part }.id
        return fake.listFolder("alice", parent).items
    }

    @Test fun mkdirThenRenameThenMoveThenDelete() = runTest {
        val c = ctl()
        val made = assertIs<WriteResult.Done>(c.mkdir("Notes", "Drafts", listed("Notes").map { it.name })).item!!
        assertTrue(made.isDir)
        val renamed = assertIs<WriteResult.Done>(c.rename(made.copy(), "Notes", "Drafts 2", listed("Notes").map { it.name })).item!!
        assertEquals("Drafts 2", renamed.name)
        val shopping = listed("Notes").first { it.name == "shopping.md" }
        val moved = assertIs<WriteResult.Done>(c.move(shopping, "Notes/shopping.md", "Notes/Drafts 2", listed("Notes/Drafts 2").map { it.name })).item!!
        assertEquals(shopping.id, moved.id)
        assertEquals(listOf("shopping.md"), listed("Notes/Drafts 2").map { it.name })
        // a folder with content goes with the dirRev it was listed with
        val folder = listed("Notes").first { it.name == "Drafts 2" }
        assertNotNull(folder.dirRev)
        assertIs<WriteResult.Done>(c.delete(folder, "Notes/Drafts 2"))
        assertTrue(listed("Notes").none { it.name == "Drafts 2" })
    }

    @Test fun badNamesAndCollisionsNeverLeave() = runTest {
        val c = ctl()
        assertIs<FilesError.InvalidName>(assertIs<WriteResult.Failed>(c.mkdir("Notes", "a/b")).error)
        assertIs<FilesError.InvalidName>(assertIs<WriteResult.Failed>(c.mkdir("Notes", "..")).error)
        assertIs<FilesError.NameExists>(assertIs<WriteResult.Failed>(c.mkdir("Notes", "SHOPPING.MD", listOf("shopping.md"))).error)
        assertTrue(fake.callLog.none { it == "apply" }, "refused before a request: ${fake.callLog}")
    }

    @Test fun aFolderCannotGoIntoItself() = runTest {
        val notes = fake.listFolder("alice").items.first { it.name == "Notes" }
        val r = ctl().move(notes, "Notes", "Notes/Sub")
        assertIs<FilesError.Cycle>(assertIs<WriteResult.Failed>(r).error)
    }

    @Test fun movingToTheSameFolderOrRenamingToTheSameNameIsNothing() = runTest {
        val shopping = listed("Notes").first { it.name == "shopping.md" }
        assertEquals(WriteResult.Done(shopping), ctl().move(shopping, "Notes/shopping.md", "Notes"))
        assertEquals(WriteResult.Done(shopping), ctl().rename(shopping, "Notes", "shopping.md"))
    }

    @Test fun aStaleItemIsRefusedNotOverwritten() = runTest {
        val c = ctl()
        val seen = listed("Notes").first { it.name == "shopping.md" }
        assertIs<WriteResult.Done>(c.rename(seen, "Notes", "list.md"))
        // somebody else renamed it meanwhile: this second rename is based on revisions that have moved on
        val r = c.rename(seen, "Notes", "other.md")
        assertTrue(assertIs<WriteResult.Failed>(r).error.retry == Retry.AFTER_REFRESH, r.toString())
    }

    @Test fun aLostAnswerThatWasAppliedIsDoneNotRepeated() = runTest {
        val shopping = listed("Notes").first { it.name == "shopping.md" }
        var applyCalls = 0
        val lossy = object : FilesBackend by fake {
            override suspend fun apply(space: String, ops: List<FileOp>): List<OpOutcome> {
                applyCalls++
                fake.apply(space, ops)
                throw FilesError.Unreachable("lost")
            }
        }
        val r = ctl(lossy).rename(shopping, "Notes", "list.md")
        assertEquals("list.md", assertIs<WriteResult.Done>(r).item?.name)
        assertEquals(1, applyCalls, "it was applied: it is not sent a second time")
    }

    @Test fun aLostRequestThatNeverArrivedIsSentOnceMoreWithTheSameId() = runTest {
        val shopping = listed("Notes").first { it.name == "shopping.md" }
        val sentIds = ArrayList<String>()
        var first = true
        val lossy = object : FilesBackend by fake {
            override suspend fun apply(space: String, ops: List<FileOp>): List<OpOutcome> {
                sentIds += ops.map { it.opId }
                if (first) { first = false; throw FilesError.Timeout("lost") }
                return fake.apply(space, ops)
            }
        }
        val r = ctl(lossy).rename(shopping, "Notes", "list.md")
        assertIs<WriteResult.Done>(r)
        assertEquals(2, sentIds.size); assertEquals(sentIds[0], sentIds[1])
    }

    @Test fun anExpiredLookupIsUnknownNotFailed() = runTest {
        val shopping = listed("Notes").first { it.name == "shopping.md" }
        val lossy = object : FilesBackend by fake {
            override suspend fun apply(space: String, ops: List<FileOp>): List<OpOutcome> = throw FilesError.Unreachable("lost")
            override suspend fun opStatus(space: String, opId: String, sentAtSec: Long?, epoch: Long?): OpStatus = OpStatus.Expired(1)
        }
        assertIs<WriteResult.Unknown>(ctl(lossy).rename(shopping, "Notes", "list.md"))
    }

    @Test fun aTrashRestoreWithALostAnswerIsUnknownBecauseTheServerKeepsNoResult() = runTest {
        val lossy = object : FilesBackend by fake {
            override suspend fun apply(space: String, ops: List<FileOp>): List<OpOutcome> = throw FilesError.Unreachable("lost")
        }
        assertIs<WriteResult.Unknown>(ctl(lossy).restoreFromTrash(TrashEntry(1, "Notes/old.md")))
    }
}
