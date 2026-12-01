// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** What a notification tap or the home widget asks the open app to show (SPEC §185). */
sealed interface NoteRequest {
    /** «+» of the widget: a new empty note. */
    data object New : NoteRequest
    /** A widget row: this phone's note. */
    data class Local(val localId: String) : NoteRequest
    /** A notification (`brain://notes/note/<id>`): the note with this Nextcloud id, if it is here. */
    data class Remote(val remoteId: Long) : NoteRequest
}

/** One pending request; the app takes it when it is on screen (AndroidNotes turns it into a key of the shared `NotesApp`). */
object NoteRequests {
    private val _pending = MutableStateFlow<NoteRequest?>(null)
    val pending: StateFlow<NoteRequest?> = _pending.asStateFlow()

    fun offer(r: NoteRequest) { _pending.value = r }

    fun take(): NoteRequest? = _pending.value.also { _pending.value = null }
}
