package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.push.PushApp
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.RemoteTask
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.push.TaskLink
import io.github.enricof64.eri.tasks.push.TasksPushChannel
import io.github.enricof64.eri.tasks.sync.TaskMerge
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** ERI Task's own push (SPEC §36.9): links, channels, and «da un'altra app» (§36.9.1). */
class TasksPushTest {
    @Test fun linksOfSharedListNotifications() {
        assertEquals(TaskLink("k1"), TaskLink.parse("brain://tasks/list/k1"))
        assertEquals(TaskLink("k1", "u-1"), TaskLink.parse("brain://tasks/list/k1/task/u-1"))
        // the server percent-encodes the uid (a Tasks.org / Apple uid may contain anything)
        assertEquals(TaskLink("k1", "a/b c+d"), TaskLink.parse("brain://tasks/list/k1/task/a%2Fb%20c%2Bd"))
        assertNull(TaskLink.parse("brain://tasks"))
        assertNull(TaskLink.parse("brain://chat/c1"))
        assertNull(TaskLink.parse("brain://tasks/list/"))
        assertNull(TaskLink.parse(null))
    }

    @Test fun aLinkResolvesByKeyAndUidOnThisPhone() {
        val mine = LocalList("L-bob", "Casa", shared = true, key = "k1")
        val other = LocalList("L2", "Lavoro", key = "k2")
        val tasks = listOf(
            LocalTask("loc-1", "L-bob", "u-1", TaskFields("Latte")),
            LocalTask("loc-2", "L2", "u-2", TaskFields("Report")),
            LocalTask("loc-3", "L-bob", "u-3", TaskFields("Vecchio"), deleted = true),
        )
        assertEquals("L-bob" to "loc-1", TaskLink("k1", "u-1").resolve(listOf(mine, other), tasks))
        assertEquals("L-bob" to null, TaskLink("k1").resolve(listOf(mine, other), tasks))
        assertEquals("L-bob" to null, TaskLink("k1", "u-3").resolve(listOf(mine, other), tasks))      // deleted
        assertEquals(null to null, TaskLink("zz", "u-9").resolve(listOf(mine, other), tasks))         // not synced yet
    }

    @Test fun channels() {
        assertEquals(TasksPushChannel.SHARED, TasksPushChannel.forMessage("system"))
        assertEquals(TasksPushChannel.REMINDERS, TasksPushChannel.forMessage("reminder"))
        // the reminders channel is the one the local alarms always used
        assertEquals("reminders", TasksPushChannel.REMINDERS.id)
        assertEquals("tasks", PushApp.TASKS)
        val msg = PushMessage.parse("""{"type":"system","title":"Lista «Casa»","body":"Bob ha aggiunto «Latte»","deep_link":"brain://tasks/list/k1/task/u-1","app":"tasks"}""")!!
        assertEquals(TaskLink("k1", "u-1"), TaskLink.parse(msg.deepLink))
    }

    @Test fun madeInAnotherAppComesFromTheServer() {
        val json = """{"id":"a.ics","list_id":"L","uid":"u","title":"Latte","done":true,"created_ext":true,"completed_ext":true}"""
        val r = BrainJson.decodeFromString(RemoteTask.serializer(), json)
        assertTrue(r.fields.createdExt); assertTrue(r.fields.completedExt)
        val base = TaskFields("Latte")
        val local = base.copy(notes = "bio")
        val m = TaskMerge.merge(base, local, r.fields)
        assertTrue(m.createdExt); assertTrue(m.completedExt); assertEquals("bio", m.notes)
        // a person known wins; reopened → nobody completed it
        assertFalse(TaskMerge.merge(base, local, r.fields.copy(createdBy = "bob")).createdExt)
        assertFalse(TaskMerge.merge(base, local, r.fields.copy(done = false, completedAt = null)).completedExt)
    }
}
