// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.agents

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.data.SafetySource
import io.github.enricof64.eri.shared.safety.SafetyRules
import io.github.enricof64.eri.shared.safety.SafetyView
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

data class SafetyUiState(val view: SafetyView = SafetyView(), val loading: Boolean = false, val error: String? = null, val busy: Boolean = false, val loaded: Boolean = false, val notice: String? = null)

/**
 * The person's safety settings (SPEC §857). The server decides every rule; this loads them, sends ONE field at a time and takes the
 * server's view back (a refusal leaves the screen as it was and says why).
 */
class SafetyViewModel(
    private val source: SafetySource,
    private val describe: (Throwable) -> String,
) : ViewModel() {
    private val _state = MutableStateFlow(SafetyUiState())
    val state: StateFlow<SafetyUiState> = _state.asStateFlow()

    private val _notices = MutableSharedFlow<String>(extraBufferCapacity = 4, onBufferOverflow = BufferOverflow.DROP_OLDEST)
    val notices: SharedFlow<String> = _notices.asSharedFlow()

    fun refresh() {
        _state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            try {
                val v = source.get()
                _state.update { it.copy(view = v, loading = false, loaded = true) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, error = describe(e)) }
            }
        }
    }

    private fun send(field: String, value: Any) {
        _state.update { it.copy(busy = true) }
        viewModelScope.launch {
            try {
                val v = source.set(field, value)
                _state.update { it.copy(view = v) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(describe(e))
                _state.update { it.copy(notice = describe(e)) }
                refresh()                                         // the server's view, also after a refusal
            } finally {
                _state.update { it.copy(busy = false) }
            }
        }
    }

    fun setRelaxed(on: Boolean) = send("relaxed", on)
    fun setGateDefault(on: Boolean) = send("human_gate_default", on)
    fun setAutonomy(level: String) = send("default_autonomy", level)
    fun setTool(id: String, on: Boolean) = send("own_toolchain", SafetyRules.toggled(_state.value.view.settings.ownToolchain, id, on))

    /** The hosts text of the screen: sent only when every line is a public host name; the bad ones come back as the notice. */
    fun saveHosts(text: String, onInvalid: (List<String>) -> Unit) {
        val (hosts, bad) = SafetyRules.parseHosts(text, _state.value.view.limits.maxHosts)
        if (bad.isNotEmpty()) { _state.update { it.copy(notice = bad.joinToString(", ")) }; onInvalid(bad); return }
        _state.update { it.copy(notice = null) }
        send("known_hosts_extra", hosts)
    }
}
