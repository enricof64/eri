package io.github.enricof64.eri.messaggi.data

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomAccumulator
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

sealed interface SignInState {
    data object SignedOut : SignInState
    data object SignedIn : SignInState
    /** The stored token stopped working (`M_UNKNOWN_TOKEN`): back to the login screen, no crash. */
    data object Expired : SignInState
}

/**
 * Owns the Matrix session and the continuous `/sync` long-poll loop that
 * keeps [rooms] and [messages] current while the app is in the foreground
 * (SPEC for this phase: no push, no background sync — see [start]/[stop]).
 */
class MatrixSyncEngine(private val api: MatrixApi, private val session: MatrixSession, private val scope: CoroutineScope) {
    private var loop: Job? = null
    private var accumulator: RoomAccumulator? = null

    private val _signIn = MutableStateFlow<SignInState>(if (session.current() != null) SignInState.SignedIn else SignInState.SignedOut)
    val signIn: StateFlow<SignInState> = _signIn.asStateFlow()

    private val _rooms = MutableStateFlow<List<ChatRoom>>(emptyList())
    val rooms: StateFlow<List<ChatRoom>> = _rooms.asStateFlow()

    private val _messages = MutableStateFlow<Map<String, List<ChatMessage>>>(emptyMap())
    val messages: StateFlow<Map<String, List<ChatMessage>>> = _messages.asStateFlow()

    private val _syncError = MutableStateFlow<String?>(null)
    val syncError: StateFlow<String?> = _syncError.asStateFlow()

    suspend fun login(homeserverUrl: String, username: String, password: String) {
        val login = api.login(homeserverUrl, username, password)
        session.save(homeserverUrl, login)
        accumulator = RoomAccumulator(login.userId)
        _signIn.value = SignInState.SignedIn
        _rooms.value = emptyList()
        _messages.value = emptyMap()
    }

    suspend fun logout() {
        stop()
        val account = session.current()
        val token = session.accessToken()
        if (account != null && token != null) runCatching { api.logout(account.homeserverUrl, token) }
        session.clear()
        accumulator = null
        _rooms.value = emptyList()
        _messages.value = emptyMap()
        _signIn.value = SignInState.SignedOut
    }

    /** Called from `onStart`: resumes (or starts) the long-poll loop. A no-op if already running. */
    fun start() {
        if (loop?.isActive == true) return
        val account = session.current() ?: return
        val acc = accumulator ?: RoomAccumulator(account.userId).also { accumulator = it }
        loop = scope.launch {
            var since = session.since()
            while (true) {
                val token = session.accessToken() ?: break
                try {
                    val sync = api.sync(account.homeserverUrl, token, since, timeoutMs = 25_000)
                    acc.applySync(sync)
                    since = sync.nextBatch
                    session.saveSince(since)
                    _rooms.value = acc.rooms()
                    _messages.value = acc.rooms().associate { it.roomId to acc.messagesFor(it.roomId) }
                    _syncError.value = null
                } catch (e: MatrixApiException) {
                    if (e.errcode == "M_UNKNOWN_TOKEN" || e.status == 401) {
                        session.clear()
                        _signIn.value = SignInState.Expired
                        break
                    }
                    _syncError.value = e.message
                    delay(5_000)
                } catch (e: Exception) {
                    _syncError.value = e.message
                    delay(5_000)
                }
            }
        }
    }

    fun stop() {
        loop?.cancel()
        loop = null
    }

    suspend fun send(roomId: String, body: String) {
        val account = session.current() ?: return
        val token = session.accessToken() ?: return
        api.sendText(account.homeserverUrl, token, roomId, body)
        // The sync loop's own long-poll will pick the echo up (own messages are not
        // optimistically inserted: it keeps the single source of truth in one place).
    }

    /** Backfills one older page for an open conversation. `false` = nothing more / not signed in. */
    suspend fun loadOlder(roomId: String): Boolean {
        val account = session.current() ?: return false
        val token = session.accessToken() ?: return false
        val acc = accumulator ?: return false
        val from = acc.backfillToken(roomId) ?: return false
        val page = api.olderMessages(account.homeserverUrl, token, roomId, from)
        if (page.chunk.isEmpty()) {
            acc.prependHistory(roomId, emptyList(), nextToken = null)
            return false
        }
        val older = page.chunk.mapNotNull { ev ->
            if (ev.type != "m.room.message") return@mapNotNull null
            val eventId = ev.eventId ?: return@mapNotNull null
            val sender = ev.sender ?: return@mapNotNull null
            val body = ev.content.str("body") ?: return@mapNotNull null
            ChatMessage(eventId, roomId, sender, sender, body, ev.originServerTs, mine = sender == account.userId)
        }
        acc.prependHistory(roomId, older, page.end)
        _messages.update { it + (roomId to acc.messagesFor(roomId)) }
        return true
    }

    fun markRead(roomId: String) {
        accumulator?.markRead(roomId)
        _rooms.value = accumulator?.rooms() ?: _rooms.value
    }
}
