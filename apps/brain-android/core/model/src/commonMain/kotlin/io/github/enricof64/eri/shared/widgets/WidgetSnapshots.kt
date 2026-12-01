// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.widgets

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/**
 * iOS widgets (SPEC §471): a WidgetKit extension is a separate process that must not open the app's SQLite or reach the network, so
 * the app writes a small JSON snapshot of what the widget shows into the App Group container (`Widgets/<app>.json`) every time its
 * data changes, and the widget only reads it. These are the three shapes; Swift decodes the same keys (`apps/brain-ios/Widgets`).
 * Titles are the only personal text in them, and the widgets mark them `privacySensitive` (hidden on a locked screen).
 */
@Serializable
data class TaskWidgetRow(val id: String, val title: String, /** `HH:mm` when the task has a time. */ val time: String? = null, val overdue: Boolean = false)

@Serializable
data class TaskWidgetSnapshot(
    val v: Int = 1,
    /** Epoch seconds when it was written. */
    val updatedAt: Long = 0,
    /** The local day it was computed for (`2026-11-24`): a widget older than the day says so. */
    val day: String = "",
    /** How many open tasks today (overdue + due), before [rows] is cut. */
    val open: Int = 0,
    val rows: List<TaskWidgetRow> = emptyList(),
)

@Serializable
data class NoteWidgetRow(val id: String, val title: String, /** Epoch seconds. */ val modified: Long = 0)

@Serializable
data class NoteWidgetSnapshot(val v: Int = 1, val updatedAt: Long = 0, val rows: List<NoteWidgetRow> = emptyList())

object WidgetSnapshots {
    const val TASK_FILE = "task.json"
    const val NOTE_FILE = "note.json"
    /** What a medium widget can show; more is never read. */
    const val MAX_ROWS = 6
    /** A row's title is cut here (a widget line is short; this also keeps the file small). */
    const val TITLE_MAX = 80

    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }

    fun encode(s: TaskWidgetSnapshot): String = json.encodeToString(TaskWidgetSnapshot.serializer(), s)
    fun encode(s: NoteWidgetSnapshot): String = json.encodeToString(NoteWidgetSnapshot.serializer(), s)
    fun decodeTasks(text: String): TaskWidgetSnapshot? = runCatching { json.decodeFromString(TaskWidgetSnapshot.serializer(), text) }.getOrNull()
    fun decodeNotes(text: String): NoteWidgetSnapshot? = runCatching { json.decodeFromString(NoteWidgetSnapshot.serializer(), text) }.getOrNull()

    fun clip(title: String): String = title.replace(Regex("\\s+"), " ").trim().take(TITLE_MAX)

    /**
     * What a tap on a widget or a notification asks of an app: `eri-<app>://new`, `eri-<app>://task/<id>`, `eri-<app>://note/<id>`,
     * `eri-chat://voice`. Returns the part after `://`, or null for a link that is not for [scheme].
     */
    fun linkTarget(url: String, scheme: String): String? {
        val prefix = "$scheme://"
        if (!url.startsWith(prefix, ignoreCase = true)) return null
        return url.substring(prefix.length).trim('/').takeIf { it.isNotEmpty() }
    }
}
