// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.data.InMemoryNoteStore
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.data.NoteQuery
import io.github.enricof64.eri.notes.sync.SyncCoordinator
import io.github.enricof64.eri.notes.sync.SyncEngine
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.ServerReachability
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class SyncEngineTest {
    private val store = InMemoryNoteStore()
    private val server = FakeNotesServer()
    private var ids = 0
    private val engine = SyncEngine(
        store = store,
        remote = server,
        clock = { server.clock },
        conflictTitle = { t, at -> "$t (conflict $at)" },
        untitled = "Untitled",
        newId = { "local-${++ids}" },
    )

    private suspend fun local(id: String) = store.get(id)!!

    /** An edit the way the editor makes it. */
    private suspend fun edit(id: String, content: String) =
        store.update(id) { it.copy(content = content, dirty = true, rev = it.rev + 1, modified = server.clock) }

    private suspend fun newLocal(content: String, title: String = content.lineSequence().first()): String {
        val id = "local-${++ids}"
        store.insert(LocalNote(id, title = title, content = content, modified = server.clock, dirty = true, rev = 1))
        return id
    }

    @Test fun noteCreatedOfflineIsPushedWhenTheServerIsBack() = runTest {
        val id = newLocal("Groceries\n- [ ] bread")
        server.offline = true
        val r1 = engine.sync()
        assertTrue(r1.offline)
        assertTrue(local(id).dirty)
        assertNull(local(id).remoteId)
        assertTrue(server.notes.isEmpty())

        server.offline = false
        val r2 = engine.sync()
        assertTrue(r2.ok)
        assertEquals(1, r2.pushed)
        val n = local(id)
        assertFalse(n.dirty)
        assertNotNull(n.remoteId)
        assertEquals(server.notes.getValue(n.remoteId!!).etag, n.etag)
        assertEquals("Groceries\n- [ ] bread", server.notes.getValue(n.remoteId!!).content)
        assertEquals(1, store.list().size, "the pull does not duplicate the note it just pushed")
    }

    @Test fun offlineEditIsPushedWithIfMatch() = runTest {
        val s = server.add("Plan", "Plan\nv1")
        engine.sync()
        val id = store.byRemoteId(s.id)!!.localId
        server.offline = true
        edit(id, "Plan\nv2 written on the train")
        assertTrue(engine.sync().offline)
        server.offline = false
        val r = engine.sync()
        assertTrue(r.ok)
        assertTrue(server.calls.any { it == "update ${s.id} if=${s.etag}" })
        assertEquals("Plan\nv2 written on the train", server.notes.getValue(s.id).content)
        assertFalse(local(id).dirty)
    }

    @Test fun conflictKeepsBothVersions() = runTest {
        val s = server.add("Plan", "Plan\noriginal")
        engine.sync()
        val id = store.byRemoteId(s.id)!!.localId
        // offline on the phone, and meanwhile edited on the laptop
        edit(id, "Plan\nphone version")
        server.editElsewhere(s.id, "Plan\nlaptop version")

        val r = engine.sync()
        assertEquals(1, r.conflicts)
        // the server's version wins in place...
        val inPlace = local(id)
        assertEquals("Plan\nlaptop version", inPlace.content)
        assertFalse(inPlace.dirty)
        assertFalse(inPlace.conflict)
        assertEquals(server.notes.getValue(s.id).etag, inPlace.etag)
        // ...and the phone's text is a new note with a badge, also on the server
        val copy = local(r.conflictCopies.single())
        assertEquals("Plan\nphone version", copy.content)
        assertTrue(copy.title.startsWith("Plan (conflict "), copy.title)
        assertTrue(copy.conflict)
        assertFalse(copy.dirty)
        assertEquals("Plan\nphone version", server.notes.getValue(copy.remoteId!!).content)
        assertEquals("Plan\nlaptop version", server.notes.getValue(s.id).content)
        assertEquals(2, server.notes.size)
        // nothing was lost anywhere
        val texts = store.list().map { it.content }.toSet()
        assertEquals(setOf("Plan\nlaptop version", "Plan\nphone version"), texts)
    }

    @Test fun sameEditOnBothSidesIsNotAConflict() = runTest {
        val s = server.add("A", "A\nx")
        engine.sync()
        val id = store.byRemoteId(s.id)!!.localId
        edit(id, "A\ny")
        server.editElsewhere(s.id, "A\ny")
        val r = engine.sync()
        assertEquals(0, r.conflicts)
        assertEquals(1, store.list().size)
        assertFalse(local(id).dirty)
    }

    @Test fun conflictWhileOfflineWaitsForTheNetwork() = runTest {
        val s = server.add("A", "A\nx")
        engine.sync()
        val id = store.byRemoteId(s.id)!!.localId
        edit(id, "A\nmine")
        server.editElsewhere(s.id, "A\ntheirs")
        server.offline = true
        assertTrue(engine.sync().offline)
        assertEquals("A\nmine", local(id).content)   // untouched until the server answers
        server.offline = false
        assertEquals(1, engine.sync().conflicts)
    }

    @Test fun deletionOfflineIsATombstoneUntilTheServerDeletes() = runTest {
        val s = server.add("Old", "Old\nto delete")
        engine.sync()
        val id = store.byRemoteId(s.id)!!.localId
        store.update(id) { it.copy(deleted = true, dirty = true, rev = it.rev + 1) }
        assertTrue(store.list().isEmpty(), "a tombstone is not shown")
        server.offline = true
        engine.sync()
        assertTrue(local(id).deleted)
        assertTrue(server.notes.containsKey(s.id))
        server.offline = false
        val r = engine.sync()
        assertEquals(1, r.deletedThere)
        assertNull(store.get(id))
        assertFalse(server.notes.containsKey(s.id))
    }

    @Test fun deletionLosesToAnEditMadeElsewhere() = runTest {
        val s = server.add("Kept", "Kept\nv1")
        engine.sync()
        val id = store.byRemoteId(s.id)!!.localId
        store.update(id) { it.copy(deleted = true, dirty = true) }
        server.editElsewhere(s.id, "Kept\nv2 from the laptop")
        val r = engine.sync()
        assertEquals(1, r.restored)
        val n = local(id)
        assertFalse(n.deleted)
        assertEquals("Kept\nv2 from the laptop", n.content)
        assertTrue(server.notes.containsKey(s.id))
    }

    @Test fun neverSyncedNoteDeletedOfflineJustGoes() = runTest {
        val id = newLocal("draft")
        store.update(id) { it.copy(deleted = true) }
        engine.sync()
        assertNull(store.get(id))
        assertTrue(server.calls.none { it.startsWith("create") })
    }

    @Test fun pullIsIncremental() = runTest {
        val a = server.add("A", "A\none")
        val b = server.add("B", "B\ntwo", category = "Work")
        server.clock += 100
        val r1 = engine.sync()
        assertEquals(2, r1.pulled)
        assertEquals("list prune=null etag=false", server.calls.last())
        val since = server.clock

        // nothing changed: 304, nothing written
        val before = store.changes.value
        engine.sync()
        assertEquals("list prune=$since etag=true", server.calls.last())
        assertEquals(before, store.changes.value)

        // one note changes elsewhere: only that one comes full and is updated
        server.editElsewhere(a.id, "A\nchanged")
        val r3 = engine.sync()
        assertEquals(1, r3.pulled)
        assertEquals("A\nchanged", store.byRemoteId(a.id)!!.content)
        assertEquals("B\ntwo", store.byRemoteId(b.id)!!.content)
        assertEquals("Work", store.byRemoteId(b.id)!!.category)
    }

    @Test fun deletedOnTheServerIsDeletedHereUnlessEditedHere() = runTest {
        val a = server.add("A", "A")
        val b = server.add("B", "B")
        engine.sync()
        val bid = store.byRemoteId(b.id)!!.localId
        server.offline = true
        edit(bid, "B\nedited offline")
        server.offline = false
        server.deleteElsewhere(a.id)
        server.deleteElsewhere(b.id)
        val r = engine.sync()
        assertNull(store.byRemoteId(a.id))
        assertEquals(1, r.deletedHere)
        // B had unsent text: created again instead of being lost
        val nb = local(bid)
        assertEquals("B\nedited offline", nb.content)
        assertFalse(nb.dirty)
        assertEquals("B\nedited offline", server.notes.getValue(nb.remoteId!!).content)
    }

    @Test fun typingDuringAPushKeepsTheNoteDirty() = runTest {
        val s = server.add("T", "T\n1")
        engine.sync()
        val id = store.byRemoteId(s.id)!!.localId
        edit(id, "T\n2")
        server.duringUpdate = { edit(id, "T\n2 and more"); server.duringUpdate = null }
        engine.sync()
        val n = local(id)
        assertTrue(n.dirty, "the second edit is not on the server yet")
        assertEquals("T\n2 and more", n.content)
        engine.sync()
        assertFalse(local(id).dirty)
        assertEquals("T\n2 and more", server.notes.getValue(s.id).content)
    }

    @Test fun updateOfANoteDeletedOnTheServerRecreatesIt() = runTest {
        val s = server.add("Gone", "Gone\nv1")
        engine.sync()
        val id = store.byRemoteId(s.id)!!.localId
        edit(id, "Gone\nv2")
        server.notes.remove(s.id)
        val r = engine.sync()
        assertEquals(1, r.restored)
        val n = local(id)
        assertEquals("Gone\nv2", server.notes.getValue(n.remoteId!!).content)
    }

    @Test fun notConfiguredStopsTheSyncAndKeepsEverything() = runTest {
        val id = newLocal("x")
        server.failure = BrainApiException(503, "notes.not_configured", "no Nextcloud")
        val r = engine.sync()
        assertEquals("notes.not_configured", r.error?.code)
        assertFalse(r.offline)
        assertTrue(local(id).dirty)
        assertEquals("notes.not_configured", store.meta(SyncEngine.META_LAST_ERROR))
        server.failure = null
        engine.sync()
        assertNull(store.meta(SyncEngine.META_LAST_ERROR))
        assertNotNull(store.meta(SyncEngine.META_LAST_SYNC))
    }

    @Test fun favoriteAndFolderTravel() = runTest {
        val s = server.add("F", "F", category = "Home", favorite = true)
        engine.sync()
        val n = store.byRemoteId(s.id)!!
        assertTrue(n.favorite)
        assertEquals(listOf("Home"), store.folders().map { it.path })
        store.update(n.localId) { it.copy(category = "Work/Projects", favorite = false, dirty = true, rev = it.rev + 1) }
        engine.sync()
        assertEquals("Work/Projects", server.notes.getValue(s.id).category)
        assertEquals(false, server.notes.getValue(s.id).favorite)
        assertEquals(listOf("Work", "Work/Projects"), store.folders().map { it.path })
        assertEquals(1, store.list(NoteQuery(folder = "Work")).size)
    }

    @Test fun coordinatorFeedsTheSharedReachabilityRule() = runTest {
        var now = 0L
        val reach = ServerReachability(backoffMs = 60_000) { now }
        val sync = SyncCoordinator(store, engine, reach, backgroundScope)
        newLocal("hello")
        server.offline = true
        assertTrue(sync.syncNow()!!.offline)
        assertFalse(reach.online())
        assertEquals(1, sync.status.value.pending)
        // the shared rule says offline: an automatic sync is skipped, a forced one tries
        assertNull(sync.syncNow())
        server.offline = false
        assertTrue(sync.syncNow(force = true)!!.ok)
        assertTrue(reach.online())
        assertEquals(0, sync.status.value.pending)
        assertNotNull(sync.status.value.lastSyncAt)
        now += 1
    }

    // ── answers that never came back (the 14 Oct duplicates) ─────────────────

    private val dropped = BrainApiException(0, "network", "connection reset")
    private val proxyTimeout = BrainApiException(504, "notes.timeout", "Nextcloud did not answer in time")

    @Test fun lostUpdateAnswerIsNotAConflict() = runTest {
        val s = server.add("Canalizzazione", "Canalizzazione\nv1")
        engine.sync()
        val id = store.byRemoteId(s.id)!!.localId
        edit(id, "Canalizzazione\nv2")
        server.loseNextAnswer = dropped
        assertTrue(engine.sync().offline)
        assertEquals("Canalizzazione\nv2", server.notes.getValue(s.id).content, "the server applied it")
        edit(id, "Canalizzazione\nv2 and more")
        val r = engine.sync()
        assertEquals(0, r.conflicts, "the server holds the phone's own text: no conflict copy")
        assertTrue(r.ok)
        assertEquals(1, server.notes.size)
        assertEquals("Canalizzazione\nv2 and more", server.notes.getValue(s.id).content)
        assertEquals(1, store.list().size)
        assertFalse(local(id).dirty)
        assertEquals(server.notes.getValue(s.id).etag, local(id).etag)
    }

    @Test fun severalLostUpdateAnswersInARowAreStillOurs() = runTest {
        val s = server.add("N", "N\n1")
        engine.sync()
        val id = store.byRemoteId(s.id)!!.localId
        edit(id, "N\n2")
        server.loseNextAnswer = proxyTimeout   // not a network error: the sync goes on
        engine.sync()
        edit(id, "N\n3")
        engine.sync()   // 412 → ours → PUT again with the new etag
        edit(id, "N\n4")
        val r = engine.sync()
        assertEquals(0, r.conflicts)
        assertEquals("N\n4", server.notes.getValue(s.id).content)
        assertEquals(1, server.notes.size)
    }

    @Test fun lostCreateAnswerIsAdoptedNotCreatedTwice() = runTest {
        val id = newLocal("Groceries\n- [ ] milk")
        server.loseNextAnswer = dropped
        assertTrue(engine.sync().offline)
        assertEquals(1, server.notes.size, "the create landed")
        assertNull(local(id).remoteId)
        val r = engine.sync()
        assertTrue(r.ok)
        assertEquals(1, r.adopted)
        assertEquals(1, server.notes.size, "not created a second time")
        assertEquals(1, store.list().size, "and not pulled as a second note either")
        val n = local(id)
        assertEquals(server.notes.keys.single(), n.remoteId)
        assertFalse(n.dirty)
        assertEquals(1, server.calls.count { it.startsWith("create") })
    }

    @Test fun lostCreateThenEditedIsAdoptedAndUpdated() = runTest {
        val id = newLocal("Trip\nday 1")
        server.loseNextAnswer = dropped
        engine.sync()
        edit(id, "Trip\nday 1\nday 2")
        val r = engine.sync()
        assertEquals(1, r.adopted)
        assertEquals(0, r.conflicts)
        assertEquals(1, server.notes.size)
        assertEquals("Trip\nday 1\nday 2", server.notes.values.single().content)
        assertEquals(1, store.list().size)
        assertFalse(local(id).dirty)
    }

    @Test fun proxyTimeoutOnACreateThatLandedIsAdoptedInTheSameSync() = runTest {
        val id = newLocal("Idea")
        server.loseNextAnswer = proxyTimeout
        val r = engine.sync()
        assertEquals(1, r.failed)
        assertEquals(1, r.adopted)
        assertEquals(1, server.notes.size)
        assertEquals(1, store.list().size)
        assertNotNull(local(id).remoteId)
    }

    @Test fun aNoteTheServerRefusesKeepsItsErrorVisible() = runTest {
        val id = newLocal("Too big")
        server.failNextCreate = BrainApiException(413, "notes.too_large", "too large")
        val r = engine.sync()
        assertEquals(1, r.failed)
        assertEquals("notes.too_large", store.meta(SyncEngine.META_LAST_ERROR))
        assertTrue(local(id).dirty)
        assertTrue(engine.sync().ok)
        assertNull(store.meta(SyncEngine.META_LAST_ERROR), "cleared once the note goes through")
    }

    @Test fun createThatReallyFailedIsCreatedOnce() = runTest {
        val id = newLocal("Idea")
        server.failNextCreate = proxyTimeout
        engine.sync()
        assertTrue(server.notes.isEmpty())
        val r = engine.sync()
        assertEquals(0, r.adopted)
        assertEquals(1, server.notes.size)
        assertEquals("Idea", server.notes.values.single().content)
        assertNotNull(local(id).remoteId)
        assertFalse(local(id).dirty)
        engine.sync()
        assertEquals(1, server.notes.size)
    }

    @Test fun lostConflictCopyCreateIsNotDuplicated() = runTest {
        val s = server.add("Plan", "Plan\noriginal")
        engine.sync()
        val id = store.byRemoteId(s.id)!!.localId
        edit(id, "Plan\nphone")
        server.editElsewhere(s.id, "Plan\nlaptop")
        server.duringUpdate = { server.duringUpdate = null; server.loseNextAnswer = proxyTimeout }
        // the PUT meets the 412 (loseNextAnswer is consumed by the copy's create, which lands)
        val r = engine.sync()
        assertEquals(1, r.conflicts)
        engine.sync()
        engine.sync()
        assertEquals(2, server.notes.size, "the laptop's note and ONE conflict copy")
        assertEquals(2, store.list().size)
    }

    @Test fun titleChangedElsewhereIsNotAConflict() = runTest {
        val s = server.add("Old title", "Body")
        engine.sync()
        val id = store.byRemoteId(s.id)!!.localId
        server.editElsewhere(s.id, "Body", title = "New title")   // only the file name changed
        edit(id, "Body and more")
        val r = engine.sync()
        assertEquals(0, r.conflicts)
        assertEquals("Body and more", server.notes.getValue(s.id).content)
        assertEquals(1, server.notes.size)
    }

    @Test fun aSyncCancelledMidWriteStillRecordsTheAnswer() = runTest {
        val s = server.add("C", "C\n1")
        engine.sync()
        val id = store.byRemoteId(s.id)!!.localId
        edit(id, "C\n2")
        lateinit var job: Job
        server.duringUpdate = { server.duringUpdate = null; job.cancel() }
        job = launch { engine.sync() }
        job.join()
        assertTrue(job.isCancelled)
        assertEquals(server.notes.getValue(s.id).etag, local(id).etag, "the etag of the write that landed is kept")
        assertFalse(local(id).dirty)
        edit(id, "C\n3")
        assertEquals(0, engine.sync().conflicts)
        assertEquals("C\n3", server.notes.getValue(s.id).content)
    }

    @Test fun typingDuringASyncDoesNotCancelIt() = runTest {
        val sync = SyncCoordinator(store, engine, null, backgroundScope, debounceMs = 10)
        val s = server.add("T", "T\n1")
        engine.sync()
        val id = store.byRemoteId(s.id)!!.localId
        var keystrokes = 0
        server.duringUpdate = {
            // a keystroke while the PUT is in flight: the editor asks for another sync
            if (keystrokes++ < 3) { edit(id, "T\n1" + "x".repeat(keystrokes)); sync.requestSoon() }
        }
        edit(id, "T\n2")
        sync.requestSoon()
        advanceUntilIdle()
        server.duringUpdate = null
        sync.syncNow()
        assertEquals(0, store.list().count { it.conflict })
        assertEquals(1, server.notes.size)
        assertEquals(local(id).content, server.notes.getValue(s.id).content)
        assertFalse(local(id).dirty)
    }

    @Test fun aNoteRestoredFromTheTrashComesBackAtTheNextSync() = runTest {
        val n = server.add("Spesa", "pane")
        engine.sync()
        assertEquals(1, store.list().size)
        server.delete(n.id)
        engine.sync()
        assertTrue(store.list().isEmpty())
        server.clock += 100                        // later pulls prune by time: the restored note is «old»
        server.add("Altro", "x")
        engine.sync()
        server.restoreFromTrash(server.trashed.keys.single())
        val r = engine.sync()
        assertTrue(r.ok)
        assertEquals(setOf("pane", "x"), store.list().map { it.content }.toSet())
        assertTrue(server.calls.contains("get ${n.id}"), "the pruned, unknown id is fetched whole: ${server.calls}")
    }
}
