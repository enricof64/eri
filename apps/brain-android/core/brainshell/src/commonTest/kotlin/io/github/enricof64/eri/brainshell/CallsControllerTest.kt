// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.CallNotice
import io.github.enricof64.eri.brainshell.sections.CallsBackend
import io.github.enricof64.eri.brainshell.sections.CallsController
import io.github.enricof64.eri.brainshell.sections.Load
import io.github.enricof64.eri.shared.model.CallRecord
import io.github.enricof64.eri.shared.model.CallSaved
import io.github.enricof64.eri.shared.model.TaskCreate
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.today.ErrorKind
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class CallsControllerTest {
    private class Fake(override val canChange: Boolean = true) : CallsBackend {
        var list = mutableListOf(
            CallRecord("c1", status = "done", contactName = "Alex", startedAt = "2026-11-26T09:00:00", saved = CallSaved(journal = true)),
            CallRecord("c2", status = "failed"),
        )
        var fail: Exception? = null
        var listCalls = 0
        val tasks = mutableListOf<TaskCreate>()
        override suspend fun calls(limit: Int): List<CallRecord> { listCalls++; fail?.let { throw it }; return list.toList() }
        override suspend fun call(id: String): CallRecord =
            (list.firstOrNull { it.id == id } ?: throw BrainApiException(404, "not_found", "no")).copy(transcript = "full text")
        override suspend fun undo(id: String): CallRecord { fail?.let { throw it }; return list.first { it.id == id }.copy(status = "undone") }
        override suspend fun delete(id: String) { fail?.let { throw it }; list.removeAll { it.id == id } }
        override suspend fun addTask(task: TaskCreate) { fail?.let { throw it }; tasks += task }
    }

    @Test fun theListLoadsOnceAndAnotherProfileLoadsAgain() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val c = CallsController(f, this)
        c.start(); c.start(); testScheduler.advanceUntilIdle()
        assertEquals(1, f.listCalls)
        assertEquals(2, assertIs<Load.Loaded<List<CallRecord>>>(c.state.value.list).value.size)
        c.reset(); testScheduler.advanceUntilIdle()
        assertEquals(2, f.listCalls)
    }

    @Test fun aFailureIsKindNotText() = runTest(StandardTestDispatcher()) {
        val f = Fake().also { it.fail = BrainApiException(401, "unauthorized", "no") }; val c = CallsController(f, this)
        c.start(); testScheduler.advanceUntilIdle()
        assertEquals(ErrorKind.AUTH, assertIs<Load.Failed>(c.state.value.list).kind)
    }

    @Test fun openingShowsTheRowAtOnceThenTheDetail() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val c = CallsController(f, this)
        c.start(); testScheduler.advanceUntilIdle()
        c.open("c1")
        assertEquals("Alex", c.state.value.selected?.contactName)
        assertIs<Load.Loading>(c.state.value.detail)
        testScheduler.advanceUntilIdle()
        assertEquals("full text", c.state.value.selected?.transcript)
        c.open(null)
        assertNull(c.state.value.selected); assertNull(c.state.value.detail)
    }

    @Test fun anUnknownIdIsNotFoundNotAnEmptyCall() = runTest(StandardTestDispatcher()) {
        val c = CallsController(Fake(), this)
        c.start(); testScheduler.advanceUntilIdle()
        c.open("nope"); testScheduler.advanceUntilIdle()
        assertTrue(c.state.value.missing)
        c.open("c1"); testScheduler.advanceUntilIdle()
        assertFalse(c.state.value.missing)
        c.open("nope"); testScheduler.advanceUntilIdle(); c.open(null)
        assertFalse(c.state.value.missing)
    }

    @Test fun undoReplacesTheCallAndReloads() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val c = CallsController(f, this)
        c.start(); testScheduler.advanceUntilIdle()
        c.undo(f.list[0]); testScheduler.advanceUntilIdle()
        assertEquals("undone", c.state.value.selected?.status)
        assertEquals(CallNotice.Undone, c.state.value.notice)
        assertFalse(c.state.value.busy)
        assertEquals(2, f.listCalls)
    }

    @Test fun deleteClosesTheDetailAndAFailureSaysWhy() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val c = CallsController(f, this)
        c.start(); testScheduler.advanceUntilIdle()
        c.open("c2"); testScheduler.advanceUntilIdle()
        c.delete(f.list[1]); testScheduler.advanceUntilIdle()
        assertNull(c.state.value.selected)
        assertEquals(CallNotice.Deleted, c.state.value.notice)
        f.fail = BrainApiException(500, "boom", "no")
        c.delete(f.list[0]); testScheduler.advanceUntilIdle()
        assertEquals(ErrorKind.SERVER, (c.state.value.notice as CallNotice.Failed).kind)
    }

    @Test fun aTaskKeepsTheCallAndMarksItCreated() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val c = CallsController(f, this)
        c.createTask(f.list[0], "Send the drawings", "2026-11-30T10:00:00"); testScheduler.advanceUntilIdle()
        assertEquals(setOf("c1/Send the drawings"), c.state.value.createdTasks)
        assertEquals("2026-11-30T09:00:00Z", f.tasks.single().dueDate)
        assertTrue(f.tasks.single().description!!.contains("Alex"))
        assertEquals(CallNotice.TaskCreated, c.state.value.notice)
    }

    @Test fun aCallStillBeingWorkedOnIsLookedAtAgainAfterTenSeconds() = runTest(StandardTestDispatcher()) {
        val f = Fake().also { it.list[1] = CallRecord("c2", status = "processing") }; val c = CallsController(f, this)
        c.start(); testScheduler.runCurrent()
        assertEquals(1, f.listCalls)
        f.list[1] = CallRecord("c2", status = "done")
        testScheduler.advanceTimeBy(10_001); testScheduler.runCurrent()
        assertEquals(2, f.listCalls)
        testScheduler.advanceUntilIdle()
        assertEquals(2, f.listCalls)
    }

    @Test fun scanningNeedsTheHostsImportAndReloadsAfterIt() = runTest(StandardTestDispatcher()) {
        val none = CallsController(Fake(), this)
        assertFalse(none.canScan)
        none.scanNow(); testScheduler.advanceUntilIdle()
        assertFalse(none.state.value.scanning)
        val f = Fake(); val c = CallsController(f, this) { "2 new" }
        assertTrue(c.canScan)
        c.start(); testScheduler.advanceUntilIdle()
        c.scanNow(); assertTrue(c.state.value.scanning)
        testScheduler.advanceUntilIdle()
        assertEquals(CallNotice.Scan("2 new"), c.state.value.notice)
        assertFalse(c.state.value.scanning)
        assertEquals(2, f.listCalls)
    }

    @Test fun aReadOnlyBackendSaysSo() {
        assertFalse(CallsController(Fake(canChange = false), kotlinx.coroutines.test.TestScope()).canChange)
    }
}
