package io.github.enricof64.eri.chat.temporary

import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsProtocol
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlin.uuid.ExperimentalUuidApi
import kotlin.uuid.Uuid

/** Where a temporary chat is (SPEC §713). */
enum class TemporaryPhase {
    /** The socket is opening, and the server has not yet said `ephemeral: true`: nothing is sent. */
    CONNECTING,

    /** The server confirmed it keeps nothing: messages may be sent. */
    READY,

    /** The socket dropped: the same session is taken up again for [RECONNECT_WINDOW_MS] (the server keeps it that long). */
    RECONNECTING,

    /** Over: closed by the person, by leaving the app, or because the connection dropped. Nothing is left on screen. */
    ENDED,

    /** It could not be opened (offline, or a server that does not know temporary chats): see [TemporaryEnd]. */
    FAILED,
}

/** Why a temporary chat is not running. */
enum class TemporaryEnd {
    /** The person ended it. */
    USER,

    /** The app left the foreground: a temporary chat does not survive that. */
    BACKGROUND,

    /** The socket closed under it (network, server restart): the server threw the session away, there is nothing to resume. */
    CONNECTION_LOST,

    /** Could not connect at all. [TemporaryChatController.open] tries again. */
    UNREACHABLE,

    /** The server answered `ready` without `ephemeral: true`: it would SAVE this chat, so nothing was sent. */
    SERVER_CANNOT,

    /** The server answered the hello with an error instead of `ready` (its code is in [TemporaryChatState.errorCode]). */
    REFUSED,
}

/**
 * The whole state of a temporary chat. [chat] is the same [ConversationState] the normal chat draws (so the same
 * reducer follows the stream), with no conversation in it: nothing here has an id on the server.
 */
/** How long a lost connection (or the app in the background) may last before the chat is over: the server's `EPHEMERAL_TTL_S`. */
const val RECONNECT_WINDOW_MS = 300_000L

data class TemporaryChatState(
    val phase: TemporaryPhase = TemporaryPhase.CONNECTING,
    val chat: ConversationState = ConversationState(),
    val end: TemporaryEnd? = null,
    /** The server's code of the last error that was not a lost connection (`ephemeral.cloud_model`...), for the screen to say in words. */
    val errorCode: String? = null,
    /** The server's id of the in-memory session: what a reconnection names. Never shown, never stored. */
    val sessionId: String? = null,
) {
    val hasMessages: Boolean get() = chat.messages.isNotEmpty()
    val running: Boolean get() = ConversationReducer.running(chat)
    val canSend: Boolean get() = phase == TemporaryPhase.READY && !running
}

/**
 * ERI's temporary chat (SPEC §713). It owns ONE WebSocket opened with `hello.ephemeral`, the messages in memory, and nothing
 * else: no archive source, no cache, no outbox, no offline queue, no preferences store, no saved state. Every way out ([end])
 * closes the socket (the server then drops the session) and empties the state; there is no way to bring it back.
 *
 * Rules, each tested in `TemporaryChatTest`:
 * - nothing is sent until `ready.ephemeral == true`;
 * - a message that cannot be sent is never queued;
 * - a dropped socket ends the chat (the server discarded it): no reconnect, no `attach`, no resend;
 * - the person can always end it, and ending wipes the messages.
 */
class TemporaryChatController(
    private val connect: suspend (ClientMessage.Hello) -> AssistTransport,
    private val baseHello: () -> ClientMessage.Hello,
    dispatcher: CoroutineDispatcher = Dispatchers.Default,
    private val newTurnId: () -> String = { newTemporaryTurnId() },
    private val nowMs: () -> Long = { kotlin.time.Clock.System.now().toEpochMilliseconds() },
) {
    private val scope = CoroutineScope(SupervisorJob() + dispatcher)
    private val _state = MutableStateFlow(TemporaryChatState())
    val state: StateFlow<TemporaryChatState> = _state.asStateFlow()

    private var transport: AssistTransport? = null
    private var worker: Job? = null
    private var generation = 0

    /** Opens the socket. Safe to call again after a failure ([retry]); a no-op while connecting or running. */
    fun open() {
        val s = _state.value
        if (s.phase == TemporaryPhase.READY || s.phase == TemporaryPhase.RECONNECTING || (s.phase == TemporaryPhase.CONNECTING && worker?.isActive == true)) return
        // single use: whatever ended it (the person, the app leaving, a dropped socket) ended it for good; a new chat is a new controller
        if (s.phase == TemporaryPhase.ENDED || (s.phase == TemporaryPhase.FAILED && s.end != TemporaryEnd.UNREACHABLE)) return
        val mine = ++generation
        _state.value = TemporaryChatState(TemporaryPhase.CONNECTING)
        worker = scope.launch {
            val t = try {
                connect(hello())
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Throwable) {
                if (mine == generation) _state.value = TemporaryChatState(TemporaryPhase.FAILED, end = TemporaryEnd.UNREACHABLE)
                return@launch
            }
            if (mine != generation) { runCatching { t.close() }; return@launch }
            transport = t
            try {
                t.incoming.collect { frame -> if (mine == generation) onFrame(t, frame) }
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (_: Throwable) {
                // falls through: a socket that fails is a socket that closed
            }
            if (mine == generation && transport === t) dropped()
        }
    }

    private var lostAt = 0L

    /** The socket closed under a running chat: keep the messages, take the same session up again for [RECONNECT_WINDOW_MS]. */
    private fun dropped() {
        val s = _state.value
        val sid = s.sessionId
        if (s.phase != TemporaryPhase.READY || sid == null) { lose(TemporaryEnd.CONNECTION_LOST); return }
        transport = null
        lostAt = nowMs()
        _state.update { it.copy(phase = TemporaryPhase.RECONNECTING, chat = ConversationReducer.fail(it.chat, null, "—")) }
        reconnect(sid)
    }

    private fun reconnect(sid: String) {
        val mine = ++generation
        worker?.cancel()
        worker = scope.launch {
            var wait = 1_000L
            while (mine == generation && nowMs() - lostAt < RECONNECT_WINDOW_MS) {
                val t = try { connect(hello(resume = sid)) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (_: Throwable) { null }
                if (t != null) {
                    if (mine != generation) { runCatching { t.close() }; return@launch }
                    transport = t
                    try { t.incoming.collect { frame -> if (mine == generation) onFrame(t, frame) } }
                    catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (_: Throwable) { }
                    if (mine != generation) return@launch
                    if (_state.value.phase == TemporaryPhase.READY) { dropped(); return@launch }   // came back, dropped again
                    transport = null
                }
                kotlinx.coroutines.delay(wait)
                wait = (wait * 2).coerceAtMost(15_000L)
            }
            if (mine == generation) lose(TemporaryEnd.CONNECTION_LOST)
        }
    }

    /** The app is in front again: try now instead of waiting for the next backoff. */
    fun onForeground() {
        val s = _state.value
        if (s.phase == TemporaryPhase.RECONNECTING) s.sessionId?.let { reconnect(it) }
    }

    /** What the server is told: a temporary chat, as ERI Chat, with none of the things that name something stored. */
    private fun hello(resume: String? = null): ClientMessage.Hello = baseHello().copy(
        ephemeral = true, client = "chat", sessionId = resume, conversationId = null, spaceId = null,
        deviceTools = emptyList(), cards = null, partials = null, tts = false,
    )

    private fun onFrame(t: AssistTransport, frame: AssistFrame) {
        val m = (frame as? AssistFrame.Message)?.message ?: return
        if (m is ServerMessage.Error && _state.value.phase == TemporaryPhase.RECONNECTING) {
            // the session is gone (older than the server's window, or the server restarted): the chat is over
            lose(TemporaryEnd.CONNECTION_LOST)
            return
        }
        if (m is ServerMessage.Error && _state.value.phase == TemporaryPhase.CONNECTING) {
            // the server refused the hello (an older one, a space it does not know...): nothing was sent, say why
            val closing = t
            generation++
            transport = null
            _state.value = TemporaryChatState(TemporaryPhase.FAILED, end = TemporaryEnd.REFUSED, errorCode = m.code)
            scope.launch { runCatching { closing.close() } }
            return
        }
        if (m is ServerMessage.Ready) {
            if (m.ephemeral) {
                _state.update { it.copy(phase = TemporaryPhase.READY, end = null, sessionId = m.sessionId) }
            } else {
                // An older server ignores the flag and would record this chat: say so and send nothing
                val closing = t
                generation++
                transport = null
                _state.value = TemporaryChatState(TemporaryPhase.FAILED, end = TemporaryEnd.SERVER_CANNOT)
                scope.launch { runCatching { closing.close() } }
            }
            return
        }
        if (_state.value.phase != TemporaryPhase.READY) return
        if (m is ServerMessage.Error && WsProtocol.isRestart(m.code)) {
            // the server is restarting: its memory (and with it the session) is going away: nothing to resume
            lose(TemporaryEnd.CONNECTION_LOST)
            return
        }
        _state.update {
            val code = (m as? ServerMessage.Error)?.code?.takeIf { c -> c.startsWith("ephemeral.") }
            it.copy(chat = ConversationReducer.onServer(it.chat, m), errorCode = code ?: it.errorCode)
        }
    }

    /** Sends [raw]. False = not sent (empty, not ready, or a turn is running): the caller keeps the text in its field. */
    fun send(raw: String): Boolean {
        val text = raw.trim()
        val t = transport
        if (text.isEmpty() || t == null || !_state.value.canSend) return false
        val turn = newTurnId()
        _state.update { it.copy(chat = ConversationReducer.userTurn(it.chat, turn, text, nowMs = nowMs())) }
        val mine = generation
        scope.launch {
            try {
                t.send(ClientMessage.Text(turnId = turn, text = text))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (_: Throwable) {
                // never queued, never retried: the chat is over
                if (mine == generation) dropped()
            }
        }
        return true
    }

    /** «Stop» on the answer being written. */
    fun stop() {
        val t = transport ?: return
        val turn = _state.value.chat.turnId ?: return
        scope.launch { runCatching { t.send(ClientMessage.Cancel(turn)) } }
    }

    /** The person ends it (or the screen is left). Wipes the messages, closes the socket. Safe to call twice. */
    fun end() = finish(TemporaryEnd.USER)

    /** The app went to the background: the chat is over, and it is still over when the app comes back. */
    fun onBackground() { if (_state.value.phase != TemporaryPhase.ENDED) finish(TemporaryEnd.BACKGROUND) }

    private fun lose(why: TemporaryEnd) = finish(why)

    private fun finish(why: TemporaryEnd) {
        generation++
        val t = transport
        transport = null
        worker?.cancel()
        worker = null
        _state.value = TemporaryChatState(TemporaryPhase.ENDED, end = why)
        if (t != null) scope.launch {
            // «End»: the server drops the session now (no resume); a lost one expires by itself
            if (why == TemporaryEnd.USER) runCatching { t.send(ClientMessage.EndSession) }
            runCatching { t.close() }
        }
    }

    /** After a failed open: a fresh try. */
    fun retry() {
        if (_state.value.phase == TemporaryPhase.FAILED) open()
    }

}

@OptIn(ExperimentalUuidApi::class)
private fun newTemporaryTurnId(): String = Uuid.random().toString()
