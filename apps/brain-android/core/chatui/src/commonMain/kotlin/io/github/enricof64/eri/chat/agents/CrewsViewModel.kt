// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.agents

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.data.CrewSource
import io.github.enricof64.eri.shared.crews.Crew
import io.github.enricof64.eri.shared.crews.CrewRun
import io.github.enricof64.eri.shared.crews.CrewState
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What the crews page shows (SPEC §854): the list, and the run of the crew that is open. */
data class CrewsUiState(
    val crews: List<Crew> = emptyList(),
    val loading: Boolean = false,
    val error: String? = null,
    /** The crew open on the run page, and the job being watched (null = not started). */
    val openId: String? = null,
    val job: String? = null,
    val run: CrewRun? = null,
    val busy: Boolean = false,
    /** What the members answered to the person's direct messages in this run (member id to its replies, oldest first). */
    val replies: Map<String, List<Pair<String, String>>> = emptyMap(),
) {
    val open: Crew? get() = crews.firstOrNull { it.id == openId }
}

/**
 * Crews of the active profile. The server decides every rule (levels, confirmation, gates, who may); this lists, starts a run,
 * watches it every [pollMs] while it goes, and answers the human gate naming the member and the moment it opened.
 */
class CrewsViewModel(
    private val source: CrewSource,
    private val describe: (Throwable) -> String,
    private val pollMs: Long = 2000,
) : ViewModel() {
    private val _state = MutableStateFlow(CrewsUiState())
    val state: StateFlow<CrewsUiState> = _state.asStateFlow()

    private val _notices = MutableSharedFlow<String>(extraBufferCapacity = 4, onBufferOverflow = BufferOverflow.DROP_OLDEST)
    val notices: SharedFlow<String> = _notices.asSharedFlow()

    private var poller: Job? = null

    fun refresh() {
        _state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            try {
                val rows = source.list()
                _state.update { it.copy(crews = rows, loading = false) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, error = describe(e)) }
            }
        }
    }

    fun open(id: String) {
        poller?.cancel()
        _state.update { it.copy(openId = id, job = null, run = null, replies = emptyMap()) }
    }

    /** A push or a link names a run (`brain://crews/<crew>/runs/<job>`): open that crew and watch that job. */
    fun openRun(crewId: String, job: String) {
        poller?.cancel()
        _state.update { it.copy(openId = crewId, job = job, run = null, replies = emptyMap(), loading = true, error = null) }
        viewModelScope.launch {
            try {
                val rows = source.list()
                _state.update { it.copy(crews = rows, loading = false) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, error = describe(e)) }
            }
        }
        watch(job)
    }

    fun back() {
        poller?.cancel()
        _state.update { it.copy(openId = null, job = null, run = null, replies = emptyMap()) }
    }

    /** The one-time confirmation of the automatic levels; the server says whether it is needed and whether this client may. */
    fun confirm() {
        val id = _state.value.openId ?: return
        guarded { val c = source.confirmAuto(id); _state.update { s -> s.copy(crews = s.crews.map { if (it.id == c.id) c else it }) } }
    }

    fun start(goal: String) {
        val id = _state.value.openId ?: return
        if (goal.isBlank()) return
        guarded {
            val job = source.run(id, goal.trim())
            _state.update { it.copy(job = job, run = null, replies = emptyMap()) }
            watch(job)
        }
    }

    private fun watch(job: String) {
        poller?.cancel()
        poller = viewModelScope.launch {
            while (true) {
                try {
                    val r = source.runView(job)
                    _state.update { if (it.job == job) it.copy(run = r) else it }
                    if (CrewState.finished(r)) break
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    _notices.tryEmit(describe(e))          // a missed poll is not the end of the run: try again
                }
                delay(pollMs)
            }
        }
    }

    /** Approve or reject the gate the run view shows now. A stale answer is refused by the server (409), then the view is read again. */
    fun decide(approve: Boolean, comment: String) {
        val job = _state.value.job ?: return
        val g = CrewState.gate(_state.value.run) ?: return
        guarded {
            try {
                source.gate(job, g.slot, g.since, approve, comment.trim())
            } finally {
                runCatching { source.runView(job) }.getOrNull()?.let { r -> _state.update { it.copy(run = r) } }
            }
        }
    }

    /** Writes to one chat member; the lead is told by the server. The reply is shown under the member. */
    fun message(slot: String, text: String) {
        val job = _state.value.job ?: return
        if (text.isBlank()) return
        guarded {
            val reply = source.message(job, slot, text.trim())
            _state.update { s -> s.copy(replies = s.replies + (slot to (s.replies[slot].orEmpty() + (text.trim() to reply)))) }
        }
    }

    private fun guarded(block: suspend () -> Unit) {
        _state.update { it.copy(busy = true) }
        viewModelScope.launch {
            try {
                block()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(describe(e))
            } finally {
                _state.update { it.copy(busy = false) }
            }
        }
    }
}
