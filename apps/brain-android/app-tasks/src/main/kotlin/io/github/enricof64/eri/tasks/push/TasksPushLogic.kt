// SPDX-License-Identifier: AGPL-3.0-only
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
