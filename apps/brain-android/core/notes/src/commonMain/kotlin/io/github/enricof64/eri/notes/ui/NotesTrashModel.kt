// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.notes.sync.NotesRemote
import io.github.enricof64.eri.shared.notes.TrashedNote
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** The «Cestino» folder (SPEC §74.5): the notes in Nextcloud's trash bin. Online only. */
data class NotesTrashState(
    val loaded: Boolean = false,
    /** false = this Nextcloud has no trash bin (deletes there are permanent). */
    val available: Boolean = true,
    val items: List<TrashedNote> = emptyList(),
    val retentionDays: Int = 30,
    val error: String? = null,
)

class NotesTrashViewModel(
    private val remote: NotesRemote,
    /** After a restore: sync, so the note comes back to the phone. */
    private val afterRestore: suspend () -> Unit,
    private val describe: (Throwable) -> String = { it.message ?: it::class.simpleName ?: "error" },
) : ViewModel() {
    private val _state = MutableStateFlow(NotesTrashState())
    val state: StateFlow<NotesTrashState> = _state.asStateFlow()

    fun load() {
        viewModelScope.launch {
            try {
                val t = remote.trash()
                _state.value = NotesTrashState(loaded = true, available = t.available, items = t.items, retentionDays = t.retentionDays)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loaded = true, error = describe(e)) }
            }
        }
    }

    fun restore(item: TrashedNote) = act { remote.restoreFromTrash(item.id); runCatching { afterRestore() } }
    fun purge(item: TrashedNote) = act { remote.purgeFromTrash(item.id) }
    fun empty() = act { remote.emptyTrash() }

    private fun act(block: suspend () -> Unit) {
        viewModelScope.launch {
            try {
                block()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(error = describe(e)) }
            }
            load()
        }
    }
}

/** Whole days left before the purge (0 = today), or null. */
fun noteDaysLeft(purgeAfter: Double?, now: Double): Int? =
    purgeAfter?.let { val d = (it - now) / 86400.0; if (d <= 0) 0 else kotlin.math.ceil(d).toInt() }

