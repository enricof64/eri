package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.data.InMemoryTaskStore
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.Member
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.data.visible
import io.github.enricof64.eri.tasks.domain.Row
import io.github.enricof64.eri.tasks.domain.TaskActions
import io.github.enricof64.eri.tasks.domain.TaskView
import io.github.enricof64.eri.tasks.domain.TaskViews
import io.github.enricof64.eri.tasks.sync.SyncEngine
import io.github.enricof64.eri.tasks.sync.TaskMerge
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import java.time.LocalDateTime
import java.time.ZoneId
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Shared lists (SPEC §36.9) on the phone: assignment views, merge, attribution through sync. */
class SharedListsTest {
    private val zone = ZoneId.of("Europe/Rome")
    private val now = LocalDateTime.of(2026, 10, 13, 10, 0).atZone(zone)
    private fun t(id: String, f: TaskFields, list: String = "S") = LocalTask(id, list, id, f)
    private val shared = LocalList("S", "Casa", shared = true, owner = "Alice", key = "k1",
        members = listOf(Member("alice", "Alice", "AL", owner = true, write = true), Member("bob", "Bob", "BO", write = true)))

    private fun titles(rows: List<Row>) = rows.filterIsInstance<Row.Item>().map { it.task.fields.title }

    @Test fun othersJobsStayOutOfTodayButNotOutOfTheList() {
        val tasks = listOf(
            t("a", TaskFields("Mine", due = "2026-10-13", assignedTo = "bob")),
            t("b", TaskFields("Alice's", due = "2026-10-13", assignedTo = "alice")),
            t("c", TaskFields("Nobody's", due = "2026-10-13")),
        )
        val today = TaskViews.rows(TaskView.Today, tasks, listOf(shared), null, emptySet(), now, me = "bob")
        assertEquals(listOf("Mine", "Nobody's"), titles(today).sorted())
        assertEquals(3, titles(TaskViews.rows(TaskView.InList("S"), tasks, listOf(shared), null, emptySet(), now, me = "bob")).size)
        assertEquals(listOf("Mine"), titles(TaskViews.rows(TaskView.Assigned, tasks, listOf(shared), null, emptySet(), now, me = "bob")))
        val counts = TaskViews.counts(tasks, null, emptySet(), now, me = "bob")
        assertEquals(2, counts["today"]); assertEquals(1, counts["assigned"])
        // never synced (me unknown): nothing hidden
        assertEquals(3, titles(TaskViews.rows(TaskView.Today, tasks, listOf(shared), null, emptySet(), now)).size)
        assertEquals("assigned", TaskView.Assigned.key()); assertEquals(TaskView.Assigned, TaskView.of("assigned"))
    }

    @Test fun assigneeIsAnEditableFieldAndAttributionIsTheServers() {
        val base = TaskFields("x", createdBy = "alice")
        val local = base.copy(assignedTo = "bob")
        val remote = base.copy(done = true, completedBy = "alice", completedAt = "2026-10-13T08:00:00Z")
        val m = TaskMerge.merge(base, local, remote)
        assertEquals("bob", m.assignedTo); assertEquals("alice", m.createdBy); assertEquals("alice", m.completedBy)
        assertNull(TaskMerge.merge(remote, remote.copy(done = false, completedAt = null), remote).completedBy)
        assertEquals(setOf("assigned_to"), TasksApi.changedKeys(base, local))
        assertEquals(JsonPrimitive("bob"), TasksApi.fieldsJson(local, setOf("assigned_to"))["assigned_to"])
        assertEquals(JsonNull, TasksApi.fieldsJson(base, setOf("assigned_to"))["assigned_to"])
        assertTrue("created_by" !in TasksApi.ALL && "completed_by" !in TasksApi.ALL, "never sent")
    }

    @Test fun attributionAndAssignmentThroughSync() = runTest {
        val server = FakeTasksServer().apply { me = "bob"; completedBy = "bob" }
        val store = InMemoryTaskStore()
        var clock = 1L
        var ids = 0
        val engine = SyncEngine(store, server, { clock++ }, { "id${++ids}" })
        val actions = TaskActions(store, { clock++ }, { "id${++ids}" })
        server.put("L2", "a.ics", TaskFields("Latte", createdBy = "alice"))
        engine.sync()
        assertEquals("bob", store.meta(SyncEngine.META_ME))
        val t = store.visible().first { it.fields.title == "Latte" }
        assertEquals("alice", t.fields.createdBy)
        actions.edit(t.localId, null) { it.copy(assignedTo = "bob") }
        actions.setDone(t.localId, true)
        engine.sync()
        val s = server.get("L2", "a.ics")!!
        assertEquals("bob", s.assignedTo); assertTrue(s.done); assertEquals("alice", s.createdBy)
        val after = store.get(t.localId)!!
        assertEquals("bob", after.fields.completedBy); assertEquals("alice", after.fields.createdBy)
    }
}
