// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import io.github.enricof64.eri.notes.data.NoteStore
import io.github.enricof64.eri.notes.eri.EriState
import io.github.enricof64.eri.notes.eri.NoteEri
import io.github.enricof64.eri.notes.sync.SyncCoordinator

/**
 * The server id of a note, sending the note first when it is new (an image or a drawing lives next to it on the server):
 * [flush] writes what is on screen, a forced sync sends it, then the store is read again. Null = it could not be sent (offline,
 * no server): the caller says «needs a sync». One sequence for Android's editor and the shared `NotesApp`.
 */
suspend fun ensureRemoteId(store: NoteStore, sync: SyncCoordinator?, localId: String, flush: () -> Unit): Long? {
    var remote = store.get(localId)?.remoteId
    if (remote == null) {
        flush()
        sync?.syncNow(force = true)
        remote = store.get(localId)?.remoteId
    }
    return remote
}

/**
 * The popup's buttons over a [NoteEri] ([eri] null = no server: they do nothing). «Add to the note» writes the summary under
 * [summaryHeading] at the cursor of [text] and tells the popup it was added.
 */
fun noteEriActions(eri: NoteEri?, state: EriState, text: NoteTextState, summaryHeading: String) = NoteEriActions(
    summarize = { eri?.summarize() }, tasks = { eri?.proposeTasks() }, remember = { eri?.remember() },
    toggleTask = { eri?.toggleTask(it) }, createTasks = { eri?.createTasks() },
    addSummary = {
        state.summary?.let { sm ->
            text.insertLines(listOf("", summaryHeading) + sm.lines())
            eri?.summaryAdded()
        }
    },
    retry = { eri?.retry() }, close = { eri?.close() },
)
