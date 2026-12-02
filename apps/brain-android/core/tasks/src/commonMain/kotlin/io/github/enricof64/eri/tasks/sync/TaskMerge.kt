// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.sync

import io.github.enricof64.eri.tasks.data.TaskFields

/**
 * Conflict rules (SPEC §36): the same task changed on the phone and elsewhere
 * (another phone, Apple Reminders, Tasks.org, an ERI agent) before a sync.
 * Three-way, field by field, against [base] = the last server version both
 * sides started from:
 *
 * - a field changed on one side only → that side's value;
 * - changed on both sides:
 *   - `done`: completed wins (completing is deliberate and never silently undone),
 *     and its completion time goes with it;
 *   - `labels`: merged as sets (additions of both, removals of both);
 *   - `notes`: never lose text — the phone's text, then the other version
 *     after a separator (unless one contains the other);
 *   - everything else (assignee and project too): the phone wins (the person just did it);
 * - who created / completed it is the server's: its value, kept while done;
 * - no [base] (a task the phone never saw on the server): the phone wins,
 *   except `done` as above.
 */
object TaskMerge {
    const val NOTES_SEPARATOR = "\n\n———\n"

    fun merge(base: TaskFields?, local: TaskFields, remote: TaskFields): TaskFields {
        fun <T> pick(b: T?, l: T, r: T, both: (T, T) -> T = { lv, _ -> lv }): T = when {
            base == null -> both(l, r)
            l == b -> r
            r == b -> l
            l == r -> l
            else -> both(l, r)
        }
        val done = pick(base?.done, local.done, remote.done) { l, r -> l || r }
        val completedAt = when {
            !done -> null
            remote.done && !local.done -> remote.completedAt
            local.done && !remote.done -> local.completedAt
            else -> local.completedAt ?: remote.completedAt
        }
        return TaskFields(
            title = pick(base?.title, local.title, remote.title),
            notes = pick(base?.notes, local.notes, remote.notes) { l, r ->
                when {
                    l.contains(r) -> l
                    r.contains(l) -> r
                    else -> l + NOTES_SEPARATOR + r
                }
            },
            done = done,
            completedAt = completedAt,
            due = pick(base?.due, local.due, remote.due),
            start = pick(base?.start, local.start, remote.start),
            priority = pick(base?.priority, local.priority, remote.priority),
            labels = pick(base?.labels, local.labels, remote.labels) { l, r -> mergeLabels(base?.labels.orEmpty(), l, r) },
            parentUid = pick(base?.parentUid, local.parentUid, remote.parentUid),
            rrule = pick(base?.rrule, local.rrule, remote.rrule),
            reminders = pick(base?.reminders, local.reminders, remote.reminders),
            position = pick(base?.position, local.position, remote.position),
            assignedTo = pick(base?.assignedTo, local.assignedTo, remote.assignedTo),
            projectId = pick(base?.projectId, local.projectId, remote.projectId),
            createdBy = remote.createdBy ?: local.createdBy,
            completedBy = if (done) remote.completedBy ?: local.completedBy else null,
            // what the server learnt about changes made in other apps (§36.9.1)
            createdExt = remote.createdBy == null && remote.createdExt,
            completedExt = done && remote.completedBy == null && remote.completedExt,
        )
    }

    private fun mergeLabels(base: List<String>, local: List<String>, remote: List<String>): List<String> {
        fun k(s: String) = s.lowercase()
        val b = base.map(::k).toSet()
        val l = local.map(::k).toSet()
        val r = remote.map(::k).toSet()
        val removed = (b - l) + (b - r)
        val out = LinkedHashMap<String, String>()
        (remote + local).forEach { if (k(it) !in removed) if (k(it) !in out) out[k(it)] = it }
        return out.values.toList()
    }
}
