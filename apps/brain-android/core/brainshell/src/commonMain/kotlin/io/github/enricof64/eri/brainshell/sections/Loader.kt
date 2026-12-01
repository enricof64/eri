// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.today.ErrorKind
import io.github.enricof64.eri.today.UiError
import io.github.enricof64.eri.today.withUiTimeout
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What a section screen shows. [Loaded.refreshing] keeps the old rows on screen while a pull-to-refresh runs. */
sealed interface Load<out T> {
    data object Loading : Load<Nothing>
    data class Loaded<T>(val value: T, val refreshing: Boolean = false, val refreshError: ErrorKind? = null) : Load<T>
    /** [kind] says why; [ErrorKind.AUTH] = the server rejected the token (401/403): the screen says so instead of «try again». */
    data class Failed(val kind: ErrorKind) : Load<Nothing> {
        val auth: Boolean get() = kind == ErrorKind.AUTH
    }
}

/** One fetch with the three states above; [refresh] runs it again keeping what is on screen. */
class Loader<T>(private val scope: CoroutineScope, private val fetch: suspend () -> T) {
    private val _state = MutableStateFlow<Load<T>>(Load.Loading)
    val state: StateFlow<Load<T>> = _state.asStateFlow()

    fun refresh() {
        _state.update { if (it is Load.Loaded) it.copy(refreshing = true, refreshError = null) else Load.Loading }
        scope.launch {
            try {
                _state.value = Load.Loaded(withUiTimeout { fetch() })
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val kind = UiError.classify(e)
                _state.update { cur ->
                    if (cur is Load.Loaded) cur.copy(refreshing = false, refreshError = kind) else Load.Failed(kind)
                }
            }
        }
    }

    /** Back to the first load (another profile). */
    fun reset() { _state.value = Load.Loading; refresh() }

    /** Fixed sample data, no server (the design gallery and the screenshots). */
    fun preview(value: T) { _state.value = Load.Loaded(value) }

    /** Replace the loaded value without a network call (an optimistic «read» mark). */
    fun update(change: (T) -> T) = _state.update { if (it is Load.Loaded) it.copy(value = change(it.value)) else it }
}

/** A [Loader] driven by a search text: [search] reloads when the text changed (the first call, on open, also loads). */
class SearchLoader<T>(scope: CoroutineScope, private val fetch: suspend (String) -> T) {
    private var text = ""
    val loader = Loader(scope) { fetch(text) }
    fun search(q: String) {
        if (q == text && loader.state.value is Load.Loaded) return
        text = q
        loader.refresh()
    }
}
