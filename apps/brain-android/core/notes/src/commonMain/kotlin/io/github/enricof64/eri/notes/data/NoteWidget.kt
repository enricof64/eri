// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.data

import io.github.enricof64.eri.shared.widgets.NoteWidgetRow
import io.github.enricof64.eri.shared.widgets.NoteWidgetSnapshot
import io.github.enricof64.eri.shared.widgets.WidgetSnapshots
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

/** «Latest notes» of the iOS widget (SPEC §471): titles only, newest first (the body never leaves the app). Pure. */
object NoteWidget {
    fun snapshot(notes: List<LocalNote>, nowSeconds: Long, max: Int = WidgetSnapshots.MAX_ROWS): NoteWidgetSnapshot =
        NoteWidgetSnapshot(
            updatedAt = nowSeconds,
            rows = notes.filter { !it.deleted && it.title.isNotBlank() }.sortedByDescending { it.modified }.take(max)
                .map { NoteWidgetRow(it.localId, WidgetSnapshots.clip(it.title), it.modified) },
        )

    /** Writes a fresh snapshot (through [write]) after every change of [store], at most one per burst. Cancel the returned job to stop. */
    fun feed(scope: CoroutineScope, store: NoteStore, clock: () -> Long, write: (String) -> Unit): Job =
        scope.launch {
            store.changes.collectLatest {
                delay(700)
                write(WidgetSnapshots.encode(snapshot(store.list(NoteQuery()), clock())))
            }
        }
}
