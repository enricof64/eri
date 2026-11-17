package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.chat.code.CodeLive
import io.github.enricof64.eri.chat.code.CodeReducer
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/** The sessions list as the page shows it. */
data class CodeListState(
    val sessions: List<CodeSession> = emptyList(),
    val loading: Boolean = false,
    val loaded: Boolean = false,
    val error: Boolean = false,
    val offline: Boolean = false,
    val access: CodeAccess = CodeAccess.UNKNOWN,
)

/** The session that is open: what the server said about it and what its event stream built (Android's `OpenSession`, trimmed). */
data class OpenCode(
    val session: CodeSession,
    val live: CodeLive = CodeLive(),
    val loading: Boolean = true,
    /** It did not load (error or timeout): «Retry», never a spinner forever. */
    val loadFailed: Boolean = false,
    /** The event stream is connected now. */
    val connected: Boolean = false,
) {
    /** The status to show: the stream's once it has spoken, else the session's. */
    val status: String get() = live.status.ifBlank { session.status }

    /** A direct session waits for the phone's approval, or was denied: nothing runs, so nothing streams. */
    val streamable: Boolean get() = session.status != CodeStatus.PENDING_APPROVAL && session.status != CodeStatus.DENIED
}

/**
 * The state of ERI Code in ERI Chat: the list of sessions and the open session with its live event stream. Plain Kotlin on a
 * scope, so it is tested without a screen and is the same code on Android and iOS (the Android app keeps its own
 * `CodeViewModel`; the rules, [CodeReducer], are shared).
 */
class CodeController(private val backend: CodeBackend, private val scope: CoroutineScope) {
    private val _list = MutableStateFlow(CodeListState())
    val list: StateFlow<CodeListState> = _list.asStateFlow()

    private val _view = MutableStateFlow<OpenCode?>(null)

    /** The open session, or null on the list. */
    val view: StateFlow<OpenCode?> = _view.asStateFlow()

    /** The id of the open session, or null on the list. */
    val open: StateFlow<String?> get() = _openId
    private val _openId = MutableStateFlow<String?>(null)

    /** The session was not found (deleted or not the person's): the page tells it once. */
    private val _notFound = MutableStateFlow(false)
    val notFound: StateFlow<Boolean> = _notFound.asStateFlow()

    private var loadJob: Job? = null
    private var streamJob: Job? = null
    private var pollJob: Job? = null
    private var attached = false

    // ── the list ────────────────────────────────────────────────────────────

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

    // ── one session ─────────────────────────────────────────────────────────

    /** Opens [id]: its state, its history, then its live stream (while the page is in front). */
    fun openSession(id: String) {
        stopListening()
        loadJob?.cancel()
        _notFound.value = false
        _openId.value = id
        val known = _list.value.sessions.firstOrNull { it.id == id } ?: CodeSession(id = id)
        _view.value = OpenCode(known)
        loadJob = scope.launch { load(id) }
    }

    fun retry() { _openId.value?.let(::openSession) }

    private suspend fun load(id: String) {
        try {
            withTimeout(OPEN_TIMEOUT_MS) {
                val s = backend.session(id)
                update(id) { it.copy(session = s) }
                // a direct session waits for the phone: nothing runs (and streams) until it is approved
                if (s.status != CodeStatus.PENDING_APPROVAL && s.status != CodeStatus.DENIED) {
                    val snap = backend.snapshot(id, 0)
                    update(id) { it.copy(live = CodeReducer.applyAll(it.live, snap.events), loading = false, loadFailed = false) }
                } else update(id) { it.copy(loading = false, loadFailed = false) }
            }
            val o = _view.value
            if (o != null && o.session.id == id) {
                if (!o.streamable) { if (attached) pollUntilStarted(id) } else if (attached) listen(id)
            }
        } catch (e: TimeoutCancellationException) {
            update(id) { it.copy(loading = false, loadFailed = true) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            if (e is BrainApiException && e.status == 404) {
                _notFound.value = true
                _openId.value = null
                _view.value = null
                refresh()
            } else update(id) { it.copy(loading = false, loadFailed = true) }
        }
    }

    /** Back to the list: the session goes on on the server, this device stops following it. */
    fun closeSession() {
        stopListening()
        loadJob?.cancel()
        _openId.value = null
        _view.value = null
        refresh()
    }

    /** The session page is in front and the app is in the foreground: follow the stream. */
    fun attach() {
        attached = true
        val id = _openId.value ?: return
        val o = _view.value ?: return
        if (o.loading || o.loadFailed) return
        if (!o.streamable) { pollUntilStarted(id); return }
        if (streamJob?.isActive != true) {
            scope.launch { refreshSession(id) }
            listen(id)
        }
    }

    /**
     * The page left the screen or the app went to the background: close the stream. With `view=1` the server shows this
     * session's approvals on screen instead of pushing them, so a stream left open would hide the push.
     */
    fun detach() {
        attached = false
        stopListening()
    }

    /** A direct session waits for the phone: look again every few seconds, and follow it once it runs. */
    private fun pollUntilStarted(id: String) {
        pollJob?.cancel()
        pollJob = scope.launch {
            while (isActive) {
                delay(POLL_MS)
                val s = runCatching { backend.session(id) }.getOrNull() ?: continue
                update(id) { it.copy(session = s) }
                if (s.status == CodeStatus.PENDING_APPROVAL) continue
                if (s.status != CodeStatus.DENIED && s.status != CodeStatus.ERROR) {
                    val snap = runCatching { backend.snapshot(id, 0) }.getOrNull()
                    if (snap != null) update(id) { it.copy(live = CodeReducer.applyAll(CodeLive(), snap.events)) }
                    if (attached) listen(id)
                }
                return@launch
            }
        }
    }

    private fun stopListening() {
        pollJob?.cancel()
        pollJob = null
        streamJob?.cancel()
        streamJob = null
        _view.value?.let { v -> _view.value = v.copy(connected = false) }
    }

    /** Follows the event stream from the last seq seen; reconnects with a back-off (1 s, doubling to 15 s). */
    private fun listen(id: String) {
        streamJob?.cancel()
        streamJob = scope.launch {
            var backoff = 1_000L
            while (isActive) {
                try {
                    val from = _view.value?.takeIf { _openId.value == id }?.live?.seq ?: return@launch
                    backend.events(id, from).collect { ev ->
                        backoff = 1_000L
                        update(id) { it.copy(connected = true) }
                        if (ev != null) onEvent(id, ev)
                    }
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    if (e is BrainApiException && e.status == 404) return@launch
                }
                update(id) { it.copy(connected = false) }
                delay(backoff)
                backoff = (backoff * 2).coerceAtMost(MAX_BACKOFF_MS)
            }
        }
    }

    private fun onEvent(id: String, ev: JsonObject) {
        update(id) { it.copy(live = CodeReducer.apply(it.live, ev)) }
        when ((ev["type"] as? JsonPrimitive)?.contentOrNull) {
            // the session's own fields (status, branch, PR, model, mode) changed: read them again
            "done", "finished", "mode", "model", "pr_status", "merged", "extended", "host_access", "net_access" ->
                scope.launch { refreshSession(id) }
        }
    }

    private suspend fun refreshSession(id: String) {
        val s = runCatching { backend.session(id) }.getOrNull() ?: return
        update(id) { it.copy(session = s) }
        _list.update { st -> st.copy(sessions = st.sessions.map { x -> if (x.id == id) s else x }) }
    }

    private fun update(id: String, f: (OpenCode) -> OpenCode) {
        _view.update { v -> if (v != null && v.session.id == id) f(v) else v }
    }

    suspend fun session(id: String): CodeSession = backend.session(id)

    companion object {
        /** A runner that does not answer must not leave the screen on its spinner. */
        const val OPEN_TIMEOUT_MS = 20_000L
        const val MAX_BACKOFF_MS = 15_000L
        const val POLL_MS = 3_000L
    }
}
