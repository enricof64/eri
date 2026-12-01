// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.agents

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.data.AgentSource
import io.github.enricof64.eri.shared.history.AgentRosterEntry
import io.github.enricof64.eri.shared.history.RosterState
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What the roster page shows (SPEC §425): the agents with their live state, sorted: what needs a look first. */
data class RosterUiState(
    val entries: List<AgentRosterEntry> = emptyList(),
    val loading: Boolean = false,
    val error: String? = null,
) {
    /** How many agents wait for the person. */
    val waiting: Int get() = RosterState.waiting(entries)

    fun find(id: String?): AgentRosterEntry? = entries.firstOrNull { it.id == id }
}

/**
 * The roster of the active profile. The server decides everything (state, pending, usage); this loads it,
 * sorts it and opens an agent's home chat. Caps are read-only here: settings are edited on the web.
 */
class RosterViewModel(
    private val source: AgentSource,
    private val describe: (Throwable) -> String,
) : ViewModel() {
    private val _state = MutableStateFlow(RosterUiState())
    val state: StateFlow<RosterUiState> = _state.asStateFlow()

    private val _notices = MutableSharedFlow<String>(extraBufferCapacity = 4, onBufferOverflow = BufferOverflow.DROP_OLDEST)
    val notices: SharedFlow<String> = _notices.asSharedFlow()

    fun refresh() {
        _state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            try {
                val rows = RosterState.sorted(source.roster())
                _state.update { it.copy(entries = rows, loading = false) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, error = describe(e)) }
            }
        }
    }

    /** The agent's home chat: the id the roster already knows, else the server creates and pins it. */
    fun openHome(entry: AgentRosterEntry, onConversation: (String) -> Unit) {
        entry.homeConversation?.let { onConversation(it); return }
        viewModelScope.launch {
            try {
                source.openHome(entry.id)?.let(onConversation)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(describe(e))
            }
        }
    }
}
