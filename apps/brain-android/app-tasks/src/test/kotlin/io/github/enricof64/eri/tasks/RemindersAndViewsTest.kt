// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.Reminder
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.reminders.Alarm
import io.github.enricof64.eri.tasks.reminders.ReminderSchedule
import io.github.enricof64.eri.tasks.reminders.Snoozes
import io.github.enricof64.eri.tasks.reminders.toAlarm
import kotlinx.serialization.json.JsonNull
import java.time.LocalDateTime
import java.time.ZoneId
import kotlinx.datetime.toKotlinTimeZone
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class RemindersAndViewsTest {
    private val zone = ZoneId.of("Europe/Rome")
    private val now = LocalDateTime.of(2026, 10, 13, 10, 0).atZone(zone).toInstant().toEpochMilli()
    private fun t(id: String, f: TaskFields) = LocalTask(id, "L1", id, f)
    private fun ms(h: Int, m: Int, d: Int = 13) = LocalDateTime.of(2026, 10, d, h, m).atZone(zone).toInstant().toEpochMilli()

    @Test fun theSharedPlanGivesOneRequestCodePerAlarm() {
        val tasks = listOf(
            t("a", TaskFields("At due", due = "2026-10-13T18:00:00+02:00", reminders = listOf(Reminder(beforeMin = 0), Reminder(beforeMin = 30)))),
            t("b", TaskFields("Day only", due = "2026-10-14", reminders = listOf(Reminder(beforeMin = 0)))),
            t("c", TaskFields("Absolute", reminders = listOf(Reminder(at = "2026-10-13T12:00:00+02:00")))),
        )
        // as TasksApplication asks for it: no cap (iOS keeps 60, Android never did)
        val plan = ReminderSchedule.alarms(tasks, now, zone.toKotlinTimeZone(), limit = Int.MAX_VALUE).map { it.toAlarm() }
        assertEquals(listOf("c" to ms(12, 0), "a" to ms(17, 30), "a" to ms(18, 0), "b" to ms(9, 0, 14)), plan.map { it.localId to it.atMillis })
        assertTrue(plan.map { it.code }.toSet().size == plan.size, "one request code per alarm")
    }

    @Test fun patchSendsExplicitNullsOnlyForChangedKeys() {
        val f = TaskFields("x", due = null, priority = 2)
        val keys = TasksApi.changedKeys(TaskFields("x", due = "2026-10-16", priority = 2), f)
        assertEquals(setOf("due"), keys)
        val json = TasksApi.fieldsJson(f, keys)
        assertEquals(JsonNull, json["due"])
        assertEquals(setOf("due"), json.keys)
    }
}

class SnoozesTest {
    private val now = 1_000_000L

    @Test fun aSnoozeInTheFutureSurvivesARebuildAndAPastOneDoesNot() {
        val stored = setOf(Snoozes.encode("t1", now + 3_600_000L), Snoozes.encode("t2", now - 1), "garbage", "|5", "t3|x")
        val alarms = Snoozes.alarms(stored, now)
        assertEquals(listOf("t1" to now + 3_600_000L), alarms.map { it.localId to it.atMillis })
        assertEquals(Snoozes.INDEX, alarms.single().index)
    }

    @Test fun aTaskIdWithABarKeepsItsId() {
        assertEquals("a|b", Snoozes.alarms(setOf(Snoozes.encode("a|b", now + 5)), now).single().localId)
    }

    @Test fun clearingATaskDropsOnlyItsSnooze() {
        val stored = setOf(Snoozes.encode("t1", now + 10), Snoozes.encode("t2", now + 20))
        assertEquals(setOf(Snoozes.encode("t2", now + 20)), Snoozes.without(stored, "t1", now))
    }

    @Test fun theAlarmCountIsCappedBelowAndroidsLimitKeepingTheEarliest() {
        val many = (1..Snoozes.MAX_ALARMS + 150).map { Alarm("t$it", now + it, 0) }.reversed()
        val capped = Snoozes.cap(many)
        assertEquals(Snoozes.MAX_ALARMS, capped.size)
        assertTrue(Snoozes.MAX_ALARMS < 500)
        assertEquals(now + 1, capped.first().atMillis)
        assertEquals(now + Snoozes.MAX_ALARMS, capped.last().atMillis)
    }
}
