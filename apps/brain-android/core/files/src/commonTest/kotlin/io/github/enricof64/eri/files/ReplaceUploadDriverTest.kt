// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/**
 * A replace job saved straight into the store (not through `UploadManager.enqueue`) is run by the queue exactly like any other:
 * this is what the documents provider relies on.
 */
class ReplaceUploadDriverTest {
    private val fake = FakeBackend()
    private val store = MemoryUploadStore()
    private val content = mutableMapOf("ref-1" to "new text".encodeToByteArray(), "ref-2" to "newer text".encodeToByteArray())
    private val src = object : UploadSource {
        override suspend fun read(source: String, offset: Long, max: Int): ByteArray {
            val b = content.getValue(source)
            return b.copyOfRange(offset.toInt().coerceAtMost(b.size), minOf(b.size, offset.toInt() + max))
        }
    }
    private val now = 1_800_000_000_000L
    private val mgr = UploadManager(fake, store, src, { now })

    private suspend fun shopping() = fake.listFolder("alice", fake.listFolder("alice").items.first { it.name == "Notes" }.id).items.first { it.name == "shopping.md" }
        .let { fake.item("alice", it.id) }

    @Test fun aSavedReplaceJobRunsFromQueuedToDoneAsANewVersion() = runTest {
        val it = shopping()
        val job = ReplaceUpload.save(store, "alice", it.path!!, content.getValue("ref-1").size.toLong(), "ref-1", it.contentRev, it.placeRev, now)
        assertTrue(!job.request.createOnly)
        assertEquals(null, mgr.drain())
        val done = store.get(job.localId)!!
        assertEquals(UploadState.DONE, done.state)
        val after = fake.item("alice", it.id)
        // the SAME item, one revision up: a replace, not a copy
        assertEquals(it.id, done.resultItemId)
        assertEquals(it.contentRev + 1, after.contentRev)
        assertEquals("new text", fake.readContent("alice", it.id).decodeToString())
    }

    @Test fun aStaleBaseIsBlockedAsAConflictAndNothingIsOverwritten() = runTest {
        val it = shopping()
        // someone else replaced the file after the edit started
        val other = UploadRequest(OpIds.newId(), it.path!!, 3, createOnly = false, baseContentRev = it.contentRev, basePlaceRev = it.placeRev)
        val h = fake.openUpload("alice", other); fake.appendUpload("alice", h.id, 0, "xyz".encodeToByteArray()); fake.commitUpload("alice", h.id)
        val job = ReplaceUpload.save(store, "alice", it.path!!, content.getValue("ref-1").size.toLong(), "ref-1", it.contentRev, it.placeRev, now)
        mgr.drain()
        val j = store.get(job.localId)!!
        assertEquals(UploadState.BLOCKED, j.state)
        assertEquals(BlockReason.CONFLICT, j.blocked)
        assertEquals("xyz", fake.readContent("alice", it.id).decodeToString())
    }

    @Test fun aSecondSaveBeforeTheFirstRunsSupersedesIt() = runTest {
        val it = shopping()
        val a = ReplaceUpload.save(store, "alice", it.path!!, 8, "ref-1", it.contentRev, it.placeRev, now)
        val b = ReplaceUpload.save(store, "alice", it.path!!, 10, "ref-2", it.contentRev, it.placeRev, now + 1)
        assertEquals(UploadState.CANCELLED, store.get(a.localId)!!.state)
        mgr.drain()
        assertEquals(UploadState.DONE, store.get(b.localId)!!.state)
        assertEquals("newer text", fake.readContent("alice", it.id).decodeToString())
        // one version, not a conflict against itself
        assertEquals(it.contentRev + 1, fake.item("alice", it.id).contentRev)
    }

    @Test fun aCreateOnlyJobOnTheSamePathIsNotSupersededByAReplace() = runTest {
        val created = UploadJob("l-1", "alice", UploadRequest(OpIds.newId(), "Notes/new.txt", 8, createOnly = true), "ref-1", now)
        store.save(created)
        ReplaceUpload.save(store, "alice", "Notes/new.txt", 10, "ref-2", 1, 1, now + 1)
        assertNotNull(store.get("l-1")); assertEquals(UploadState.QUEUED, store.get("l-1")!!.state)
    }
}
