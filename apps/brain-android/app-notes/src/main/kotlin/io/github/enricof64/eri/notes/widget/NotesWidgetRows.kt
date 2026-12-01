// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.widget

import io.github.enricof64.eri.notes.data.LocalNote

/** A row of the widget (from the phone's database: works offline). */
data class WidgetNote(val localId: String, val title: String, val favorite: Boolean)

/** Which notes the widget shows (SPEC §185): favourites first, then the most recently changed. Pure, unit-tested. */
object NotesWidgetRows {
    const val MAX = 12

    fun pick(notes: List<LocalNote>, untitled: String, max: Int = MAX): List<WidgetNote> =
        notes.asSequence()
            .filter { !it.deleted }
            .sortedWith(compareByDescending<LocalNote> { it.favorite }.thenByDescending { it.modified }.thenBy { it.localId })
            .take(max)
            .map { WidgetNote(it.localId, it.title.trim().ifBlank { untitled }, it.favorite) }
            .toList()
}
