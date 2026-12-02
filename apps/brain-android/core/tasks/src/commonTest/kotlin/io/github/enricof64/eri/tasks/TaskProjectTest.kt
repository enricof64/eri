// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.tasks.data.InMemoryTaskStore
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.RemoteTask
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.domain.TaskOps
import io.github.enricof64.eri.tasks.sync.SyncEngine
import io.github.enricof64.eri.tasks.sync.TaskMerge
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** `project_id` on a task: the wire, the merge, the offline queue and what happens when the server refuses it. */
class TaskProjectTest {
    private val server = FakeTasksServer()
    private val store = InMemoryTaskStore()
    private var clock = 1_000L
    private var ids = 0
    private val engine = SyncEngine(store, server, { clock++ }, { "id${++ids}" })
    private val actions = TaskOps(store, { clock++ }, { "id${++ids}" })

    private suspend fun local(title: String) = store.all().first { it.fields.title == title }

    // ── the wire ────────────────────────────────────────────────────────────
    @Test fun theProjectIsSentAndAClearedOneTravelsAsAnExplicitNull() {
        val set = TasksApi.fieldsJson(TaskFields("x", projectId = "pr_acme"), setOf("project_id"))
        assertEquals("\"pr_acme\"", set["project_id"].toString())
        val cleared = TasksApi.fieldsJson(TaskFields("x", projectId = null), setOf("project_id"))
        assertEquals("null", cleared["project_id"].toString(), "a removed project must reach the server")
        assertTrue("project_id" in TasksApi.ALL)
        assertEquals(setOf("project_id"), TasksApi.changedKeys(TaskFields("x"), TaskFields("x", projectId = "pr_acme")))
        assertEquals(emptySet(), TasksApi.changedKeys(TaskFields("x", projectId = "p"), TaskFields("x", projectId = "p")))
    }

    @Test fun theServerJsonIsReadAndOldJsonStillDecodes() {
        val t = BrainJson.decodeFromString(RemoteTask.serializer(),
            """{"id":"a","list_id":"L1","title":"t","ref":"abc123","project_id":"pr_acme","unknown_future_key":1}""")
        assertEquals("pr_acme", t.projectId); assertEquals("pr_acme", t.fields.projectId)
        val old = BrainJson.decodeFromString(RemoteTask.serializer(), """{"id":"a","list_id":"L1","title":"t"}""")
        assertNull(old.projectId)
        // a LocalTask saved by the previous version (no projectId anywhere) is read back
        val saved = BrainJson.decodeFromString(LocalTask.serializer(),
            """{"localId":"l1","listId":"L1","uid":"u1","fields":{"title":"vecchio","assigned_to":"erin"}}""")
        assertNull(saved.fields.projectId); assertEquals("erin", saved.fields.assignedTo)
    }

    // ── the merge ───────────────────────────────────────────────────────────
    @Test fun mergeTakesTheProjectChangedOnOneSideOrThePhonesWhenBothChanged() {
        val base = TaskFields("t")
        assertEquals("pr_a", TaskMerge.merge(base, TaskFields("t", projectId = "pr_a"), base).projectId)
        assertEquals("pr_b", TaskMerge.merge(base, base, TaskFields("t", projectId = "pr_b")).projectId)
        assertEquals("pr_a", TaskMerge.merge(base, TaskFields("t", projectId = "pr_a"), TaskFields("t", projectId = "pr_b")).projectId)
        assertNull(TaskMerge.merge(TaskFields("t", projectId = "pr_a"), TaskFields("t", projectId = null), TaskFields("t", projectId = "pr_a")).projectId)
    }

    // ── offline first ───────────────────────────────────────────────────────
    @Test fun aProjectSetOfflineIsQueuedAndPushed() = runTest {
        server.put("L1", "a.ics", TaskFields("Bozza"))
        engine.sync()
        server.offline = true
        val t = local("Bozza")
        actions.edit(t.localId) { it.copy(projectId = "pr_acme") }
        assertTrue(engine.sync().offline)
        assertEquals("pr_acme", local("Bozza").fields.projectId, "readable and filterable offline")
        assertTrue(local("Bozza").dirty)
        server.offline = false
        engine.sync()
        assertEquals("pr_acme", server.get("L1", "a.ics")!!.projectId)
        assertFalse(local("Bozza").dirty)
    }

    @Test fun aNewTaskWithAProjectIsCreatedWithIt() = runTest {
        engine.sync()
        actions.add(TaskFields("Nuovo", projectId = "pr_acme"), "L1")
        engine.sync()
        assertEquals("pr_acme", server.tasks.values.first { it.title == "Nuovo" }.projectId)
    }

    @Test fun theProjectComesFromAnotherClientAndClearsAgain() = runTest {
        server.put("L1", "a.ics", TaskFields("Bozza", projectId = "pr_acme"))
        engine.sync()
        assertEquals("pr_acme", local("Bozza").fields.projectId)
        server.put("L1", "a.ics", TaskFields("Bozza", projectId = null))
        engine.sync()
        assertNull(local("Bozza").fields.projectId)
        actions.edit(local("Bozza").localId) { it.copy(projectId = null, notes = "x") }
        engine.sync()
        assertNull(server.get("L1", "a.ics")!!.projectId)
    }

    // ── refused by the server ───────────────────────────────────────────────
    @Test fun aRefusedProjectRevertsAndTheOtherEditsStillGoThrough() = runTest {
        server.put("L1", "a.ics", TaskFields("Bozza"))
        engine.sync()
        server.refuseProject = "tasks.project_not_found"
        val t = local("Bozza")
        actions.edit(t.localId) { it.copy(projectId = "pr_gone", notes = "da fare presto") }
        engine.sync()
        val after = local("Bozza")
        assertNull(after.fields.projectId, "back to what the server has")
        assertEquals("da fare presto", server.get("L1", "a.ics")!!.notes, "the rest of the edit is not lost")
        assertFalse(after.dirty, "nothing stays stuck in the queue")
        assertNull(store.meta(SyncEngine.META_LAST_ERROR), "the clean retry ends the sync without an error")
    }

    @Test fun aRefusedProjectOnCreateStillCreatesTheTask() = runTest {
        engine.sync()
        server.refuseProject = "tasks.project_shared_list"
        actions.add(TaskFields("Nuovo", projectId = "pr_acme"), "L1")
        engine.sync()
        val made = server.tasks.values.first { it.title == "Nuovo" }
        assertNull(made.projectId)
        assertNull(local("Nuovo").fields.projectId)
        assertFalse(local("Nuovo").dirty)
    }
}
