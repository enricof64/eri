// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The Send-to destination picker: new folder here, search for folders, and the status of the upload that follows (invented data). */
class SharePickerTest {
    /** The answer to the first write is lost AFTER the server applied it. */
    private class LosesFirstAnswer(private val inner: FilesBackend) : FilesBackend by inner {
        var lose = true
        var writes = 0
        var down = true
        override suspend fun opStatus(space: String, opId: String, sentAtSec: Long?, epoch: Long?): OpStatus = if (down) throw FilesError.Unreachable("offline") else inner.opStatus(space, opId, sentAtSec, epoch)
        override suspend fun apply(space: String, ops: List<FileOp>): List<OpOutcome> {
            writes++
            val r = inner.apply(space, ops)
            if (lose) { lose = false; throw FilesError.Unreachable("lost") }
            return r
        }
    }

    private val fake = FakeBackend()
    private var n = 0
    private fun ids() = "0190c0de-0000-4000-8000-" + (++n).toString().padStart(12, '0')
    private fun repo(b: FilesBackend = fake) = FilesRepository(b, "owner", MemoryFilesCache(), now = { 1L })
    private suspend fun picker(b: FilesBackend = fake, r: FilesRepository = repo(b)) =
        FolderPicker(r, b.spaces(), writerFor = { WriteController(b, it, ::ids, { 1_800_000_000L }) })

    @Test fun aNewFolderIsMadeHereAndBecomesTheDestination() = runTest {
        val p = picker(); p.start(); p.openSpace(p.writable.first { it.name == "alice" })
        assertTrue(p.canCreateHere)
        val r = assertIs<FolderPicker.Create.Created>(p.createFolder("Nova trip"))
        assertEquals("Nova trip", r.destination.path)
        assertEquals("Nova trip", p.destination!!.path)
        // and a subfolder inside an existing folder
        p.up(); p.open(p.folders.first { it.item.name == "Notes" })
        assertEquals("Notes/Luna", assertIs<FolderPicker.Create.Created>(p.createFolder("Luna")).destination.path)
    }

    @Test fun aTakenOrBadNameIsRefusedBeforeAnyRequest() = runTest {
        val p = picker(); p.start(); p.openSpace(p.writable.first { it.name == "alice" })
        assertIs<FilesError.NameExists>(assertIs<FolderPicker.Create.Failed>(p.createFolder("notes")).error)
        assertIs<FilesError.InvalidName>(assertIs<FolderPicker.Create.Failed>(p.createFolder("a/b")).error)
        assertEquals("", p.destination!!.path)
    }

    @Test fun noNewFolderWhereThePersonCannotAddOrWithoutAWriter() = runTest {
        val p = picker(); p.start()
        assertFalse(p.canCreateHere)                          // the list of spaces: no place yet
        assertTrue(p.writable.none { it.name == "bob-shared" })
        val plain = FolderPicker(repo(), fake.spaces(), lockedSpace = "alice"); plain.start()
        assertFalse(plain.canCreateHere)                      // a move has no writer
    }

    @Test fun aLostAnswerWaitsAndRetryingNeverMakesTwoFolders() = runTest {
        val b = LosesFirstAnswer(fake)
        val p = picker(b); p.start(); p.openSpace(p.writable.first { it.name == "alice" })
        val w = assertIs<FolderPicker.Create.Waiting>(p.createFolder("Nova scans"))
        assertEquals("Nova scans", w.name)
        assertEquals("", p.destination!!.path)                // still here: nothing is lost, the file has not moved
        b.down = false
        val again = assertIs<FolderPicker.Create.Created>(p.settleCreate(w))
        assertEquals("Nova scans", again.destination.path)
        assertEquals(1, b.writes)                             // asked, not sent again
        assertEquals(1, fake.listFolder("alice").items.count { it.name == "Nova scans" })
    }

    @Test fun searchFindsFoldersWithTheirPathAndNotFilesOrReadOnlySpaces() = runTest {
        val p = picker(); p.start()
        val f = assertIs<FolderPicker.Found.Folders>(p.searchFolders("2026"))
        assertEquals(listOf("Taxes/2026"), f.entries.map { it.path })
        assertTrue(f.entries.all { it.item.isDir })
        assertTrue(assertIs<FolderPicker.Found.Folders>(p.searchFolders("shopping")).entries.isEmpty())   // a file, not a folder
        assertTrue(assertIs<FolderPicker.Found.Folders>(p.searchFolders("   ")).entries.isEmpty())
    }

    @Test fun choosingAFoundFolderMakesItTheDestination() = runTest {
        val p = picker(); p.start()
        val hit = assertIs<FolderPicker.Found.Folders>(p.searchFolders("insurance")).entries.single()
        p.goTo(hit)
        val d = assertNotNull(p.destination)
        assertEquals("family", d.space); assertEquals("Insurance", d.path)
        assertTrue(p.canChooseHere)
    }

    @Test fun offlineTheFoldersAlreadySeenAnswer() = runTest {
        val cache = MemoryFilesCache()
        FilesRepository(fake, "owner", cache, now = { 1L }).folder("alice", null, "")   // the phone has seen the top of alice
        val down = object : FilesBackend by fake {
            override suspend fun searchNames(query: String, space: String?, limit: Int): List<FileItem> = throw FilesError.Unreachable("offline")
        }
        val p = FolderPicker(FilesRepository(down, "owner", cache, now = { 1L }), fake.spaces())
        val f = assertIs<FolderPicker.Found.Folders>(p.searchFolders("notes"))
        assertTrue(f.offline)
    }

    private fun job(id: String, state: UploadState, size: Long = 100, offset: Long = 0) =
        UploadJob(id, "alice", UploadRequest("op-$id", "Nova/$id.pdf", size), "ref", 0, state = state, offset = offset)

    @Test fun theStatusWalksReceivedQueuedSendingDoneAndKnowsAVanishedJobIsDone() {
        var t = ShareTrack(emptyList()); assertEquals(SharePhase.RECEIVED, t.phase)
        t = ShareTrack(listOf(job("a", UploadState.QUEUED), job("b", UploadState.QUEUED)))
        assertEquals(SharePhase.QUEUED, t.phase)
        t = t.advance(listOf(job("a", UploadState.UPLOADING, offset = 50), job("b", UploadState.QUEUED)))
        assertEquals(SharePhase.QUEUED, t.phase)              // the earliest step wins
        assertEquals(25, t.percent)
        t = t.advance(listOf(job("a", UploadState.UPLOADING, offset = 100), job("b", UploadState.UPLOADING, offset = 0)))
        assertEquals(SharePhase.SENDING, t.phase)
        t = t.advance(listOf(job("b", UploadState.UPLOADING, offset = 100)))    // a left the queue: uploaded
        assertEquals(1, t.doneCount); assertEquals(SharePhase.SENDING, t.phase)
        t = t.advance(emptyList())
        assertEquals(SharePhase.DONE, t.phase); assertEquals(100, t.percent)
    }

    @Test fun aBlockedFileIsAFailureThatNamesTheFile() {
        val t = ShareTrack(listOf(job("a", UploadState.UPLOADING), job("b", UploadState.BLOCKED)))
        assertEquals(SharePhase.FAILED, t.phase)
        assertEquals(listOf("b"), t.failed.map { it.localId })
    }

    @Test fun theLastDestinationSurvivesTheRoundTrip() {
        val d = Destination("alice", "id-1", "Notes/Nova", "Nova")
        assertEquals(d, DestinationCodec.decode(DestinationCodec.encode(d)))
        val root = Destination("family", null, "", "Family")
        assertEquals(root, DestinationCodec.decode(DestinationCodec.encode(root)))
        assertNull(DestinationCodec.decode("junk")); assertNull(DestinationCodec.decode(null))
    }
}
