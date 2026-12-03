// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import io.github.enricof64.eri.phone.PhoneContainer
import io.github.enricof64.eri.phone.domain.ItemState
import io.github.enricof64.eri.phone.domain.NoteOutbox
import io.github.enricof64.eri.phone.resources.Res
import io.github.enricof64.eri.phone.resources.note_state_done
import io.github.enricof64.eri.phone.resources.note_state_failed
import io.github.enricof64.eri.phone.resources.note_state_gave_up
import io.github.enricof64.eri.phone.resources.note_state_processing
import io.github.enricof64.eri.phone.resources.note_state_waiting
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.jetbrains.compose.resources.getString
import java.text.DateFormat
import java.util.Date

/**
 * What became of the notes left for [number]: «waiting for the network» (still in the outbox), «processing» / «saved in the Brain» /
 * «not processed» (the server's own status of the note, asked for the sent ones). Shown on the contact page, so the person sees the
 * note go from the popup to the call's history without opening the Brain app. Off the main thread; a server that does not answer
 * leaves the line at «processing».
 */
suspend fun noteStatusLines(app: PhoneContainer, number: String): List<String> = withContext(Dispatchers.IO) {
    app.noteOutbox.load()
    val items = NoteOutbox.waiting(app.noteOutbox.items.value, PhoneNumbers::matchKey, number)
        .sortedByDescending { it.createdAtMillis }.take(5)
    if (items.isEmpty()) return@withContext emptyList()
    val api = if (items.any { it.state == ItemState.SENT }) app.brain() else null
    val fmt = DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT)
    items.map { it ->
        val state = when (it.state) {
            ItemState.PENDING -> getString(Res.string.note_state_waiting)
            ItemState.GAVE_UP -> getString(Res.string.note_state_gave_up)
            ItemState.SENT -> {
                val status = it.serverId?.let { id -> runCatching { api?.callDetail(id)?.status }.getOrNull() }
                when (status) {
                    "done" -> getString(Res.string.note_state_done)
                    "failed", "empty", "excluded" -> getString(Res.string.note_state_failed)
                    else -> getString(Res.string.note_state_processing)
                }
            }
        }
        fmt.format(Date(it.createdAtMillis)) + " · " + state
    }
}
