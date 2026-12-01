// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.push.PushApp
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.tasks.data.RemoteTask
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.push.TaskLink
import io.github.enricof64.eri.tasks.push.TasksPushChannel
import io.github.enricof64.eri.tasks.sync.TaskMerge
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** ERI Task's own push (SPEC §36.9): links, channels, and «da un'altra app» (§36.9.1). */
class TasksPushTest {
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
