// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.push

import io.github.enricof64.eri.shared.push.ChannelImportance

/**
 * ERI Task's notification channels. The reminders channel keeps the id the
 * local alarms always used ([io.github.enricof64.eri.tasks.reminders.ReminderScheduler.CHANNEL]).
 */
enum class TasksPushChannel(val id: String, val importance: ChannelImportance) {
    /** What the others add, complete, assign or delete in a shared list. */
    SHARED("shared_lists_v1", ChannelImportance.DEFAULT),
    /** Task reminders (local alarms, and reminders the server may send). */
    REMINDERS("reminders", ChannelImportance.HIGH);

    companion object {
        fun forMessage(type: String): TasksPushChannel =
            if (type.lowercase() == "reminder") REMINDERS else SHARED
    }
}

/** Pure parts of ERI Task's notification grouping (unit-tested without a device). */
object TasksNotifLogic {
    /** One Android group per shared list (and one for everything else), so a busy list folds into a single stack. */
    fun groupKey(link: String?): String =
        TaskLink.parse(link)?.let { "eri.tasks.list.${it.listKey.hashCode().toUInt().toString(16)}" } ?: "eri.tasks.other"

    /** A stable id for the group's summary notification, apart from the children's ids. */
    fun summaryId(group: String): Int = ("summary:" + group).hashCode()
}
