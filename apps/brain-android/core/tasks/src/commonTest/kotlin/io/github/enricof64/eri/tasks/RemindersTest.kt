// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.data.InMemoryTaskStore
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.Reminder
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.TaskOps
import io.github.enricof64.eri.tasks.reminders.ReminderAction
import io.github.enricof64.eri.tasks.reminders.ReminderAlarm
import io.github.enricof64.eri.tasks.reminders.ReminderController
import io.github.enricof64.eri.tasks.reminders.ReminderEvent
import io.github.enricof64.eri.tasks.reminders.ReminderPermission
import io.github.enricof64.eri.tasks.reminders.ReminderSchedule
import io.github.enricof64.eri.tasks.reminders.ReminderPlatform
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.runTest
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toInstant
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** «Now» = Tuesday 13 October 2026, 10:00, Rome: the same cases as Android's `RemindersAndViewsTest.alarmTimes`. */
class RemindersTest {
    private val zone = TimeZone.of("Europe/Rome")
    private fun ms(h: Int, m: Int, d: Int = 13) = LocalDateTime(2026, 10, d, h, m).toInstant(zone).toEpochMilliseconds()
    private val now = ms(10, 0)
    private fun t(id: String, f: TaskFields) = LocalTask(id, "L1", id, f)

    private val tasks = listOf(
        t("a", TaskFields("At due", due = "2026-10-13T18:00:00+02:00", reminders = listOf(Reminder(beforeMin = 0), Reminder(beforeMin = 30)))),
        t("b", TaskFields("Day only", notes = "first line\nsecond", due = "2026-10-14", reminders = listOf(Reminder(beforeMin = 0)))),
        t("c", TaskFields("Absolute", reminders = listOf(Reminder(at = "2026-10-13T12:00:00+02:00")))),
        t("d", TaskFields("Past", due = "2026-10-13T09:00:00+02:00", reminders = listOf(Reminder(beforeMin = 0)))),
        t("e", TaskFields("Done", done = true, due = "2026-10-13T20:00:00+02:00", reminders = listOf(Reminder(beforeMin = 0)))),
    )

    @Test fun alarmTimes() {
        val plan = ReminderSchedule.alarms(tasks, now, zone)
        assertEquals(listOf("c" to ms(12, 0), "a" to ms(17, 30), "a" to ms(18, 0), "b" to ms(9, 0, 14)), plan.map { it.localId to it.atMillis })
        assertEquals(plan.size, plan.map { it.id }.toSet().size, "one request id per alarm")
    }

    @Test fun bodyIsTheTimeOrTheFirstLineOfTheNotes() {
        val plan = ReminderSchedule.alarms(tasks, now, zone).associateBy { it.localId + it.index }
        assertEquals("18:00", plan["a0"]!!.body)
        assertEquals("first line", plan["b0"]!!.body)
        assertEquals("", plan["c0"]!!.body)
    }

    @Test fun onlyTheEarliestWithinTheLimitAndHorizon() {
        val many = (1..100).map { i -> t("t$i", TaskFields("T$i", due = "2026-10-14T08:00:00+02:00", reminders = listOf(Reminder(beforeMin = i)))) }
        assertEquals(60, ReminderSchedule.alarms(many, now, zone).size)
        val far = listOf(t("x", TaskFields("far", due = "2027-03-01T08:00:00+01:00", reminders = listOf(Reminder(beforeMin = 0)))))
        assertTrue(ReminderSchedule.alarms(far, now, zone).isEmpty())
    }

    /** A notification centre that records what it was given. */
    private class FakePlatform(var permission: ReminderPermission, val answer: ReminderPermission = ReminderPermission.ALLOWED) : ReminderPlatform {
        var asked = 0
        var scheduled: List<ReminderAlarm> = emptyList()
        val extra = mutableMapOf<String, ReminderAlarm>()
        val cancelled = mutableListOf<String>()
        override suspend fun permission() = permission
        override suspend fun requestPermission(): ReminderPermission { asked++; permission = answer; return permission }
        override suspend fun replaceAll(alarms: List<ReminderAlarm>) { scheduled = alarms }
        override suspend fun scheduleOne(alarm: ReminderAlarm, id: String) { extra[id] = alarm }
        override suspend fun cancel(localId: String) { cancelled += localId }
        override suspend fun pendingCount() = scheduled.size + extra.size
        override fun openSystemSettings() {}
    }

    private suspend fun controller(p: FakePlatform, scope: kotlinx.coroutines.CoroutineScope): Pair<ReminderController, InMemoryTaskStore> {
        val store = InMemoryTaskStore()
        store.setLists(listOf(LocalList("L1", "Inbox")))
        tasks.forEach { store.insert(it) }
        return ReminderController(store, p, scope, { now }, { zone }, TaskOps(store, { now }, { "n" }, { zone })) to store
    }

    @Test fun schedulesWhenAllowed() = runTest {
        val p = FakePlatform(ReminderPermission.ALLOWED)
        val (c, _) = controller(p, backgroundScope)
        c.refresh()
        assertEquals(4, p.scheduled.size)
        assertEquals(0, p.asked)
        assertEquals(4, c.state.value.scheduled)
    }

    @Test fun asksOnceWhenThereIsSomethingToRingAndNobodyAnswered() = runTest {
        val p = FakePlatform(ReminderPermission.UNKNOWN)
        val (c, _) = controller(p, backgroundScope)
        c.refresh(); c.refresh()
        assertEquals(1, p.asked)
        assertEquals(4, p.scheduled.size)
    }

    @Test fun deniedSchedulesNothingAndDoesNotAsk() = runTest {
        val p = FakePlatform(ReminderPermission.DENIED)
        val (c, _) = controller(p, backgroundScope)
        c.refresh()
        assertEquals(0, p.asked)
        assertTrue(p.scheduled.isEmpty())
        assertEquals(ReminderPermission.DENIED, c.state.value.permission)
    }

    @Test fun doneSnoozeAndOpenFromANotification() = runTest {
        val p = FakePlatform(ReminderPermission.ALLOWED)
        val (c, store) = controller(p, backgroundScope)
        c.handle(ReminderEvent(ReminderAction.DONE, "a"))
        assertTrue(store.get("a")!!.fields.done)
        assertEquals(listOf("a"), p.cancelled)
        c.handle(ReminderEvent(ReminderAction.SNOOZE, "c"))
        val snoozed = p.extra[ReminderAlarm.snoozeId("c")]!!
        assertEquals(now + ReminderController.SNOOZE_MS, snoozed.atMillis)
        assertEquals("Absolute", snoozed.title)
        c.handle(ReminderEvent(ReminderAction.OPEN, "b"))
        assertEquals("b", c.opened.first())
    }
}
