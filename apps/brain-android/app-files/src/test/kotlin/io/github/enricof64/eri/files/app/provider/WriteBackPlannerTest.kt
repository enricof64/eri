// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.UploadJob
import io.github.enricof64.eri.files.UploadRequest
import io.github.enricof64.eri.files.UploadState
import kotlinx.coroutines.runBlocking
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertIs
import kotlin.test.assertTrue

class WriteBackPlannerTest {
    private val opened = FileItem("id-1", "plan.txt", size = 5, etag = "3-abc", contentRev = 3, placeRev = 2, path = "Notes/plan.txt")
    private fun plan(current: CurrentItem, failed: Boolean = false, changed: Boolean = true, taken: List<String> = emptyList()) =
        WriteBackPlanner.plan(opened, failed, changed, current, taken, "Android", "2027-01-02")

    @Test fun theSameRevisionIsTheNextVersionBasedOnWhatTheEditStartedFrom() {
        val p = assertIs<WriteBackPlan.Replace>(plan(CurrentItem.Known(opened)))
        assertEquals("Notes/plan.txt", p.path)
        assertEquals(3L, p.baseContentRev)
        assertEquals(2L, p.basePlaceRev)
    }

    @Test fun aRenameMeanwhileFollowsTheItemToItsNewPath() {
        val moved = opened.copy(path = "Archive/plan.txt")
        assertEquals("Archive/plan.txt", assertIs<WriteBackPlan.Replace>(plan(CurrentItem.Known(moved))).path)
    }

    @Test fun aNewerRevisionBecomesACopyNextToTheOriginal() {
        val p = assertIs<WriteBackPlan.ConflictCopy>(plan(CurrentItem.Known(opened.copy(etag = "4-def", contentRev = 4))))
        assertEquals("Notes", p.parentPath)
        assertEquals("plan (conflict Android 2027-01-02).txt", p.name)
    }

    @Test fun aServerThatCannotBeAskedIsAlwaysACopyNeverABlindOverwrite() {
        assertIs<WriteBackPlan.ConflictCopy>(plan(CurrentItem.Unknown))
    }

    @Test fun aDeletedItemIsSavedAsACopyToo() { assertIs<WriteBackPlan.ConflictCopy>(plan(CurrentItem.Gone)) }

    @Test fun theCopyNameIsMadeUniqueAgainstTheFolder() {
        val first = "plan (conflict Android 2027-01-02).txt"
        assertEquals("plan (conflict Android 2027-01-02) (2).txt", assertIs<WriteBackPlan.ConflictCopy>(plan(CurrentItem.Unknown, taken = listOf(first))).name)
    }

    @Test fun aWriterThatFailedSendsNothing() { assertEquals(WriteBackPlan.Discard, plan(CurrentItem.Known(opened), failed = true)) }

    @Test fun nothingWrittenSendsNothing() { assertEquals(WriteBackPlan.Discard, plan(CurrentItem.Known(opened), changed = false)) }

    @Test fun anItemWithoutAPathIsNotGuessed() { assertEquals(WriteBackPlan.Discard, WriteBackPlanner.plan(opened.copy(path = null), false, true, CurrentItem.Known(opened), emptyList(), "Android", "2027-01-02")) }
}

/** The zero-byte create of `createDocument`: DONE or an exception, never an id for anything else. */
class SyncCreateTest {
    private val now = { 1_800_000_000_000L }

    @Test fun anEmptyFileIsCreatedWithNoContentAndTheItemIdComesBack() = runBlocking {
        val fake = FakeBackend()
        val id = SyncCreate.run(fake, "alice", "Notes/todo.txt", now)
        val item = fake.item("alice", id)
        assertEquals("todo.txt", item.name)
        assertEquals(0L, item.size)
        assertTrue(fake.callLog.none { it == "appendUpload" }, "no byte is appended for an empty file")
    }

    @Test fun anExistingNameIsNeverReplaced() {
        val fake = FakeBackend()
        val e = assertFailsWith<IllegalArgumentException> { runBlocking { SyncCreate.run(fake, "alice", "Notes/shopping.md", now) } }
        assertEquals("name_exists", e.message)
        assertTrue(runBlocking { fake.readContent("alice", fake.listFolder("alice", fake.listFolder("alice").items.first { it.name == "Notes" }.id).items.first { it.name == "shopping.md" }.id) }.isNotEmpty())
    }

    @Test fun aBackoffIsAnErrorNotAnId() {
        val fake = FakeBackend().also { it.failures.addLast(FilesError.Busy("later")) }
        val e = assertFailsWith<java.io.FileNotFoundException> { runBlocking { SyncCreate.run(fake, "alice", "Notes/todo.txt", now) } }
        assertEquals("network", e.message)
    }

    @Test fun aReadOnlySpaceIsForbidden() {
        val fake = FakeBackend()
        val e = assertFailsWith<java.io.FileNotFoundException> { runBlocking { SyncCreate.run(fake, "bob-shared", "todo.txt", now) } }
        assertEquals("forbidden", e.message)
    }

    @Test fun aLostCommitAnswerIsNotConfirmedNeverAnId() {
        val job = UploadJob("l", "alice", UploadRequest("o", "Notes/todo.txt", 0, createOnly = true), "", 0, state = UploadState.CHECKING)
        assertEquals("not_confirmed", SyncCreate.failure(job).message)
    }
}
