// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.push

import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask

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

        /** Percent-decoding of one path segment (a `+` stays a plus); null on a broken `%` escape. */
        private fun decode(s: String): String? {
            val out = ArrayList<Byte>(s.length)
            var i = 0
            while (i < s.length) {
                if (s[i] == '%') {
                    val hex = if (i + 3 <= s.length) s.substring(i + 1, i + 3) else return null
                    if (!hex.all { it in '0'..'9' || it in 'a'..'f' || it in 'A'..'F' }) return null
                    out.add(hex.toInt(16).toByte()); i += 3
                } else {
                    val j = if (s[i].isHighSurrogate() && i + 1 < s.length) i + 2 else i + 1
                    out.addAll(s.substring(i, j).encodeToByteArray().toList()); i = j
                }
            }
            return out.toByteArray().decodeToString()
        }
    }

    /** (list id, task local id) on THIS phone; null parts = not (yet) here. */
    fun resolve(lists: List<LocalList>, tasks: List<LocalTask>): Pair<String?, String?> {
        val list = lists.firstOrNull { it.key == listKey }
        val task = taskUid?.let { uid -> tasks.firstOrNull { it.uid == uid && !it.deleted && (list == null || it.listId == list.id) } }
        return (list?.id ?: task?.listId) to task?.localId
    }
}

/** `brain://checkin/<id>`: the check-in notification (SPEC §792). ERI Task opens its card; any other id shape is refused. */
object CheckinLink {
    const val PREFIX = "brain://checkin/"
    private val ID = Regex("^[A-Za-z0-9_-]{1,32}$")

    fun parse(link: String?): String? =
        link?.takeIf { it.startsWith(PREFIX) }?.removePrefix(PREFIX)?.substringBefore('?')?.takeIf { ID.matches(it) }
}
