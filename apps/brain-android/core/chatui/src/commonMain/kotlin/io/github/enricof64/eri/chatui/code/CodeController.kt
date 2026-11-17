package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** The sessions list as the page shows it. */
data class CodeListState(
    val sessions: List<CodeSession> = emptyList(),
    val loading: Boolean = false,
    val loaded: Boolean = false,
    val error: Boolean = false,
    val offline: Boolean = false,
    val access: CodeAccess = CodeAccess.UNKNOWN,
)

/**
 * The state of ERI Code in ERI Chat: the list of sessions and which one is open. Plain Kotlin on a scope, so it is
 * tested without a screen and is the same code on Android and iOS (the Android app still has its own `CodeViewModel`).
 */
class CodeController(private val backend: CodeBackend, private val scope: CoroutineScope) {
    private val _list = MutableStateFlow(CodeListState())
    val list: StateFlow<CodeListState> = _list.asStateFlow()

    private val _open = MutableStateFlow<String?>(null)

    /** The id of the open session, or null on the list. */
    val open: StateFlow<String?> = _open.asStateFlow()

    fun refresh() {
        _list.update { it.copy(loading = true, error = false, offline = false) }
        scope.launch {
            try {
                val rows = CodeRules.ordered(backend.sessions())
                _list.update { it.copy(sessions = rows, loading = false, loaded = true, access = CodeAccess.OK) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val access = CodeRules.accessOf(e)
                _list.update {
                    it.copy(
                        loading = false, loaded = true, access = access ?: it.access,
                        error = access == null, offline = access == null && e is BrainApiException && e.isNetwork,
                    )
                }
            }
        }
    }

    /** Loads the list the first time the page shows. */
    fun ensureLoaded() { if (!_list.value.loaded && !_list.value.loading) refresh() }

    fun openSession(id: String) { _open.value = id }

    fun closeSession() { _open.value = null; refresh() }

    suspend fun session(id: String): CodeSession = backend.session(id)
}
