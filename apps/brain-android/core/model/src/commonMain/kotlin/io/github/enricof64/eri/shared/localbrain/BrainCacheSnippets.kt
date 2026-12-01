// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.localbrain

import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.Today

/**
 * Server answers → brain-cache snippets. Short, plain, with English field
 * labels (the model answers in the user's language anyway): the whole point is
 * to fit many facts in a small context.
 */
object BrainCacheSnippets {

    fun today(t: Today): List<CacheSnippet> = buildList {
        val day = t.date.orEmpty()
        t.events.value.orEmpty().forEach { e ->
            val time = if (e.allDay) "all day ${e.start.take(10)}" else "${e.start.take(16).replace('T', ' ')} – ${e.end.take(16).replace('T', ' ')}"
            add(snippet(CacheKinds.TODAY, e.summary.ifBlank { "event" }, listOfNotNull("event $time", e.location?.let { "at $it" }, e.description?.take(200)).joinToString(", "), "calendar"))
        }
        t.tasks.value?.let { tasks ->
            (tasks.overdue.map { it to "overdue" } + tasks.dueSoon.map { it to "due soon" }).distinctBy { it.first.id }.forEach { (task, why) ->
                add(snippet(CacheKinds.TODAY, task.title, "task $why${task.dueDate?.let { d -> ", due ${d.take(10)}" } ?: ""}", "tasks"))
            }
        }
        t.birthdays.value.orEmpty().forEach { b ->
            val name = b.name ?: b.firstName ?: b.nickname ?: return@forEach
            add(snippet(CacheKinds.TODAY, name, "birthday${b.birthdate?.let { ", born $it" } ?: ""}${b.age?.let { ", turns $it" } ?: ""}", "contacts"))
        }
        t.reminders.value.orEmpty().forEach { r ->
            add(snippet(CacheKinds.TODAY, r.title, "reminder${r.nextExpectedDate?.let { " on $it" } ?: ""}${r.contactName?.let { " ($it)" } ?: ""}", "contacts"))
        }
        if (day.isNotEmpty() && isNotEmpty()) add(0, snippet(CacheKinds.TODAY, "Today $day", "day of this agenda: $day", "today"))
    }

    fun memories(items: List<MemoryItem>): List<CacheSnippet> = items.filter { it.memory.isNotBlank() }.map { m ->
        snippet(CacheKinds.MEMORIES, m.category ?: "memory", m.memory.take(400), "memories")
    }

    fun tasks(items: List<BrainTask>): List<CacheSnippet> = items.filter { !it.done && it.title.isNotBlank() }.map { t ->
        snippet(CacheKinds.TASKS, t.title, listOfNotNull("open task", t.dueDate?.let { "due ${it.take(10)}" }, t.description?.take(200)).joinToString(", "), "tasks")
    }

    fun contacts(items: List<ContactSummary>): List<CacheSnippet> = items.map { c ->
        snippet(CacheKinds.CONTACTS, c.label, c.subtitle?.take(300) ?: "contact", "contacts")
    }

    fun notifications(items: List<InboxNotification>): List<CacheSnippet> = items.filter { it.title.isNotBlank() || it.body.isNotBlank() }.map { n ->
        snippet(CacheKinds.NOTIFICATIONS, n.title.ifBlank { n.category }, n.body.take(300), n.source ?: n.category)
    }

    private fun snippet(kind: String, title: String, text: String, source: String) =
        CacheSnippet(kind = kind, title = title.trim().take(120), text = text.trim(), source = source)
}
