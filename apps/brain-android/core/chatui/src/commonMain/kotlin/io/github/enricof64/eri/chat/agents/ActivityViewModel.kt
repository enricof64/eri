// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.agents

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.agentsactivity.AgentsActivity
import io.github.enricof64.eri.shared.agentsactivity.AgentsActivityRules
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/** What the «Now» tab draws. [activity] `null` = the server does not offer it (the tab is not listed). */
data class ActivityUiState(
    val activity: AgentsActivity? = null,
    val loaded: Boolean = false,
    val loading: Boolean = false,
    val error: String? = null,
)

/**
 * «Who is doing what» (`GET /v1/agents/activity`) of the active profile: read when the screen opens and whenever the tab is
 * shown again ([refresh]); the screen polls while the tab is open. A failed read keeps what was shown
 * ([AgentsActivityRules.afterRead]) and says so.
 */
class ActivityViewModel(
    private val read: suspend () -> AgentsActivity?,
    private val describe: (Throwable) -> String = { it.message ?: "error" },
) : ViewModel() {
    private val _state = MutableStateFlow(ActivityUiState())
    val state: StateFlow<ActivityUiState> = _state.asStateFlow()
    private var job: Job? = null

    init { refresh() }

    fun refresh() {
        job?.cancel()
        job = viewModelScope.launch {
            _state.value = _state.value.copy(loading = true)
            val r = try {
                Result.success(read())
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Result.failure(e)
            }
            val cur = _state.value
            _state.value = ActivityUiState(
                activity = AgentsActivityRules.afterRead(cur.activity, r), loaded = true, loading = false,
                error = r.exceptionOrNull()?.let(describe),
            )
        }
    }
}
