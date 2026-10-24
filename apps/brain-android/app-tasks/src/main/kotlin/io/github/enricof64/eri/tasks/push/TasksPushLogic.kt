package io.github.enricof64.eri.tasks.push

import io.github.enricof64.eri.shared.push.ChannelImportance
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import java.net.URLDecoder

/**
 * Where an ERI Task notification leads (SPEC §36.9): `brain://tasks/list/<key>`
 * — the shared list's `key`, the same in every member's app (list ids differ
 * per person) — optionally `/task/<uid>` (the iCalendar UID, also the same
 * for everybody). Pure, unit-tested.
 */
data class TaskLink(val listKey: String, val taskUid: String? = null) {
    companion object {
        const val ROOT = "brain://tasks"
        private const val PREFIX = "brain://tasks/list/"

        fun parse(link: String?): TaskLink? {
            if (link == null || !link.startsWith(PREFIX) || link.length > 512) return null
            val parts = link.removePrefix(PREFIX).split("/")
            val key = decode(parts[0])?.takeIf { it.isNotBlank() && it.length <= 64 } ?: return null
            val uid = if (parts.size >= 3 && parts[1] == "task") decode(parts[2])?.takeIf { it.isNotBlank() && it.length <= 255 } else null
            return TaskLink(key, uid)
        }

        private fun decode(s: String): String? =
            runCatching { URLDecoder.decode(s.replace("+", "%2B"), "UTF-8") }.getOrNull()
    }

    /** (list id, task local id) on THIS phone; null parts = not (yet) here. */
    fun resolve(lists: List<LocalList>, tasks: List<LocalTask>): Pair<String?, String?> {
        val list = lists.firstOrNull { it.key == listKey }
        val task = taskUid?.let { uid -> tasks.firstOrNull { it.uid == uid && !it.deleted && (list == null || it.listId == list.id) } }
        return (list?.id ?: task?.listId) to task?.localId
    }
}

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
