// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.usage

import io.github.enricof64.eri.shared.history.UsageReport
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** Where the Usage screen reads from (`GET /v1/usage`); null = this server or backend has no such page. */
fun interface UsageSource {
    suspend fun usage(days: Int, group: String, scope: String): UsageReport?
}

data class UsageUiState(
    val days: Int = 30,
    val group: String = "day",
    val scope: String = "me",
    /** Tokens or answers on the chart; null = tokens when any were counted, else answers. */
    val tokensMetric: Boolean? = null,
    val report: UsageReport? = null,
    val loading: Boolean = false,
    /** The server has no Usage page (older server): the screen says so, no error. */
    val unavailable: Boolean = false,
    val error: String? = null,
)

/** The state behind the Usage screen: one choice at a time (period, view, whose use), the data reloaded after each. */
class UsageModel(
    private val source: UsageSource,
    private val scope: CoroutineScope,
    private val describe: (Throwable) -> String,
) {
    private val _state = MutableStateFlow(UsageUiState())
    val state: StateFlow<UsageUiState> = _state.asStateFlow()
    private var seq = 0

    fun load() {
        val mine = ++seq
        val s = _state.value
        _state.update { it.copy(loading = true, error = null) }
        scope.launch {
            try {
                val r = source.usage(s.days, s.group, s.scope)
                if (mine == seq) _state.update { it.copy(report = r ?: it.report, unavailable = r == null, loading = false) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (mine == seq) _state.update { it.copy(loading = false, error = describe(e)) }
            }
        }
    }

    fun setDays(days: Int) { _state.update { it.copy(days = days) }; load() }
    fun setGroup(group: String) { _state.update { it.copy(group = group) }; load() }
    fun setScope(scope: String) { _state.update { it.copy(scope = scope) }; load() }
    fun setTokensMetric(tokens: Boolean) { _state.update { it.copy(tokensMetric = tokens) } }
}
