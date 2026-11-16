package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.net.BrainApiException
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
    data class Loaded<T>(val value: T, val refreshing: Boolean = false, val refreshError: String? = null) : Load<T>
    /** [auth] = the server rejected the token (401/403): the screen says so instead of «try again». */
    data class Failed(val auth: Boolean, val detail: String) : Load<Nothing>
}

/** One fetch with the three states above; [refresh] runs it again keeping what is on screen. */
class Loader<T>(private val scope: CoroutineScope, private val fetch: suspend () -> T) {
    private val _state = MutableStateFlow<Load<T>>(Load.Loading)
    val state: StateFlow<Load<T>> = _state.asStateFlow()

    fun refresh() {
        _state.update { if (it is Load.Loaded) it.copy(refreshing = true, refreshError = null) else Load.Loading }
        scope.launch {
            try {
                _state.value = Load.Loaded(fetch())
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val auth = (e as? BrainApiException)?.isAuth == true
                val detail = (e as? BrainApiException)?.message ?: e.message ?: e::class.simpleName.orEmpty()
                _state.update { cur ->
                    if (cur is Load.Loaded) cur.copy(refreshing = false, refreshError = detail) else Load.Failed(auth, detail)
                }
            }
        }
    }

    /** Replace the loaded value without a network call (an optimistic «read» mark). */
    fun update(change: (T) -> T) = _state.update { if (it is Load.Loaded) it.copy(value = change(it.value)) else it }
}
