// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.offline

import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.data.ChatCache
import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsProtocol
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.ChatErrorInfo
import io.github.enricof64.eri.shared.net.ChatErrorKind
import io.github.enricof64.eri.shared.net.ChatErrorKinds
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/** Told when a queued message is on the server (its chat should reload), or a chat started offline now exists. */
fun interface OfflineListener {
    fun settled(conversationId: String, draftKey: String?)
}

/**
 * The offline side of ERI Chat on iOS (SPEC §392): the messages written while the server could not be reached, kept on disk
 * and sent when it answers again; and the offline copy of the list and the chats ([cache]).
 *
 * One rule runs through it: **a message is sent at most once.** Its `turn_id` is made when the person presses Send and never
 * changes; a message whose delivery is uncertain is looked up in its chat before it is sent again; one chat is delivered one
 * message at a time and the next waits for the answer (the server only recognises a repeated `turn_id` while it is the running
 * or the last finished turn, SPEC §16.8.1). And **nothing expires**: only the server having it, or the person's Cancel,
 * takes a message out. Everything runs on the controller's single scope; the store is not thread-safe on purpose.
 */
class OfflineModel(
    private val backend: ChatBackend,
    private val store: PendingStore,
    /** The offline copy of the list and the chats; null = none (messages can still be queued). */
    val cache: ChatCache?,
    private val scope: CoroutineScope,
    private val hello: () -> ClientMessage.Hello,
    private val now: () -> Long = { kotlin.time.Clock.System.now().toEpochMilliseconds() },
    /** Waits between automatic tries while the app is in front; empty = no automatic retry (tests, previews). */
    private val backoffMs: List<Long> = listOf(5_000L, 15_000L, 30_000L, 60_000L, 120_000L),
    /** How long one delivery waits for the answer before leaving the message to be looked up (the answer goes on on the server). */
    private val turnTimeoutMs: Long = 10 * 60_000L,
) : io.github.enricof64.eri.chat.conversation.OfflineQueue {
    var listener: OfflineListener? = null

    /** True = hold the delivery pass (SPEC §404.5): a work chat is acting, and the queue only holds personal messages. */
    var hold: () -> Boolean = { false }

    private val _pending = MutableStateFlow<List<PendingMessage>>(emptyList())
    /** The messages to draw as «waiting to send», oldest first (the live ones are ordinary bubbles). */
    override val pending: StateFlow<List<PendingMessage>> = _pending.asStateFlow()

    private val _reachable = MutableStateFlow<Boolean?>(null)
    /** null = not known yet; false = the last call could not reach the server; true = it answered. */
    override val reachable: StateFlow<Boolean?> = _reachable.asStateFlow()

    private var job: Job? = null
    private val wake = Channel<Unit>(Channel.CONFLATED)

    /** Reads the queue of this profile; whatever was in flight when the app closed is looked up before it is sent again. */
    fun start() {
        store.recover()
        publish()
        if (_pending.value.isNotEmpty()) flushNow()
    }

    /** A message may wait only while no work chat is the one acting (SPEC §404.5). */
    override fun accepts(): Boolean = !hold()

    override fun noteReachable(ok: Boolean) { _reachable.value = ok }

    private fun publish() { _pending.value = store.all().filter { it.visible } }

    /** The sent-through-the-chat message: kept on disk until the server confirms it. */
    override fun live(m: PendingMessage) { store.put(m.copy(state = PendingState.LIVE)) }

    /** The server confirmed, refused or stopped [turnId]: nothing to look up afterwards. */
    override fun settled(turnId: String) { if (store.all().any { it.turnId == turnId && it.state == PendingState.LIVE }) store.remove(turnId) }

    /** The message that could not go: queued [PendingState.QUEUED] (never sent) or [PendingState.VERIFY] (maybe sent), with why. */
    override fun queue(m: PendingMessage, sent: Boolean, cause: Throwable) {
        val info = ChatErrorKinds.of(cause)
        store.put(m.copy(state = if (sent) PendingState.VERIFY else PendingState.QUEUED, errorKind = info.kind.name, errorCode = info.code, createdAtMs = m.createdAtMs.takeIf { it > 0 } ?: now()))
        publish()
        flushSoon()
    }

    /** Queued before a send is even tried (the server is known to be unreachable). */
    override fun queue(m: PendingMessage) {
        store.put(m.copy(state = PendingState.QUEUED, createdAtMs = m.createdAtMs.takeIf { it > 0 } ?: now()))
        publish()
        flushSoon()
    }

    /** «Retry» on a failed message (or «Send now» on a waiting one). */
    override fun retry(turnId: String) {
        store.update(turnId) { if (it.state == PendingState.FAILED) it.copy(state = PendingState.VERIFY, errorKind = null, errorCode = "") else it }
        publish()
        flushNow()
    }

    /**
     * «Cancel»: the message leaves the queue and its text is given back (so it is not lost). Not while it is being sent.
     * It may still have reached the server if its state was [PendingState.VERIFY].
     */
    override fun cancel(turnId: String): String? {
        val m = store.all().firstOrNull { it.turnId == turnId } ?: return null
        if (m.state == PendingState.SENDING) return null
        store.remove(turnId)
        publish()
        return m.text
    }

    /** The messages of one chat (an open conversation, or a new chat started offline). */
    fun of(conversationId: String?, draftKey: String?): List<PendingMessage> =
        _pending.value.filter { m -> if (conversationId != null) m.conversationId == conversationId else draftKey != null && m.draftKey == draftKey }

    /** The chat of a live message exists now: a message looked up after a crash must go to it, not to a second new chat. */
    override fun adopt(turnId: String, conversationId: String) =
        store.update(turnId) { if (it.state == PendingState.LIVE) it.copy(conversationId = conversationId, draftKey = null, create = null) else it }

    /** A page of [conversationId] was loaded: a live message it already holds is not looked up later. */
    override fun reconcile(conversationId: String, messages: List<io.github.enricof64.eri.chat.conversation.UiMessage>) {
        store.all().filter { it.state == PendingState.LIVE && it.conversationId == conversationId && PendingRules.stored(it, messages) }
            .forEach { store.remove(it.turnId) }
    }

    /** Is there something waiting in this chat? A new message then joins the back of the queue. */
    override fun hasWaiting(conversationId: String?, draftKey: String?): Boolean = of(conversationId, draftKey).isNotEmpty()

    override fun flushNow() {
        wake.trySend(Unit)
        flushSoon()
    }

    private fun flushSoon() {
        if (job?.isActive == true) return
        job = scope.launch { run() }
    }

    fun close() { job?.cancel() }

    private suspend fun run() {
        var step = 0
        while (true) {
            val again = pass()
            if (!again || backoffMs.isEmpty()) return
            val wait = backoffMs[minOf(step, backoffMs.size - 1)]
            step++
            // a wake-up (resume, Retry, a successful load) tries at once and starts the waits over
            if (withTimeoutOrNull(wait) { wake.receive() } != null) step = 0
        }
    }

    /** One delivery pass over every chat; true = something is left that waiting can fix. */
    private suspend fun pass(): Boolean {
        if (hold()) return true
        var again = false
        val groups = LinkedHashMap<String, MutableList<PendingMessage>>()
        store.all().forEach { groups.getOrPut(it.group) { mutableListOf() } += it }
        for ((_, list) in groups) {
            for (snapshot in list) {
                // fresh from the store: delivering the one before may have changed this one (the id of the chat just created)
                val m = store.all().firstOrNull { it.turnId == snapshot.turnId } ?: continue
                when (m.state) {
                    PendingState.LIVE -> break              // the open chat is sending it
                    PendingState.FAILED -> break            // the person decides; later messages of the chat wait behind it
                    else -> when (deliver(m)) {
                        Step.DONE -> Unit
                        Step.RETRY -> { again = true; break }
                        Step.FAILED -> break
                    }
                }
            }
        }
        return again
    }

    private enum class Step { DONE, RETRY, FAILED }

    private suspend fun deliver(first: PendingMessage): Step {
        val turn = first.turnId
        val verify = first.state == PendingState.VERIFY
        store.update(turn) { it.copy(state = PendingState.SENDING, attempts = it.attempts + 1) }
        publish()
        // 1. the chat (created once; its id is saved BEFORE the text is sent, so a crash never creates it twice)
        var cid = first.conversationId
        var created = false
        if (cid == null) {
            cid = try { backend.create(first.create ?: ConversationCreate()).id } catch (e: CancellationException) { store.update(turn) { it.copy(state = PendingState.QUEUED) }; throw e }
                catch (e: Exception) { return failed(turn, e, back = PendingState.QUEUED) }
            val key = first.draftKey
            store.updateAll { if (it.turnId == turn || (key != null && it.draftKey == key && it.conversationId == null)) it.copy(conversationId = cid) else it }
            created = true
            publish()
        }
        // 2. maybe sent already: look before sending again
        if (verify && !created) {
            val page = try { backend.page(cid) } catch (e: CancellationException) { store.update(turn) { it.copy(state = PendingState.VERIFY) }; throw e }
                catch (e: Exception) { return failed(turn, e, back = PendingState.VERIFY) }
            if (PendingRules.stored(first, page.messages.map(ConversationReducer::fromArchive))) return delivered(turn, cid, first.draftKey)
        }
        // 3. send it, over a transport of its own (frames of this chat never touch the one on screen), and wait for the end of the turn
        val conn = try { backend.connect(hello().copy(client = "chat")) } catch (e: CancellationException) { store.update(turn) { it.copy(state = PendingState.QUEUED) }; throw e }
            catch (e: Exception) { return failed(turn, e, back = if (verify) PendingState.VERIFY else PendingState.QUEUED) }
        try {
            val outcome = coroutineScope {
                val result = CompletableDeferred<Outcome>()
                val reader = launch {
                    try {
                        conn.incoming.collect { f -> if (f is AssistFrame.Message) outcomeOf(f.message, turn)?.let { result.complete(it) } }
                        result.complete(Outcome.Closed)
                    } catch (e: CancellationException) { throw e } catch (_: Exception) { result.complete(Outcome.Closed) }
                }
                try {
                    conn.send(ClientMessage.Text(
                        turnId = turn, text = first.text, conversationId = cid, model = first.model, mode = first.mode,
                        thinking = first.thinking, reasoningLevel = first.reasoningLevel, parentId = first.parentId, replyTo = first.replyTo,
                    ))
                } catch (e: CancellationException) { throw e } catch (e: Exception) {
                    reader.cancel()
                    return@coroutineScope Outcome.SendFailed(e)   // outcome unknown: the text may have gone
                }
                val o = withTimeoutOrNull(turnTimeoutMs) { result.await() } ?: Outcome.Closed
                reader.cancel()
                o
            }
            _reachable.value = outcome !is Outcome.SendFailed
            return when (outcome) {
                Outcome.Done -> delivered(turn, cid, first.draftKey)
                Outcome.Closed, Outcome.NotDone -> { store.update(turn) { it.copy(state = PendingState.VERIFY) }; publish(); Step.RETRY }
                is Outcome.Refused -> failedInfo(turn, outcome.info, back = PendingState.VERIFY)
                is Outcome.SendFailed -> failed(turn, outcome.cause, back = PendingState.VERIFY)
            }
        } catch (e: CancellationException) {
            store.update(turn) { it.copy(state = PendingState.VERIFY) }
            throw e
        } finally {
            runCatching { conn.close() }
        }
    }

    private sealed class Outcome {
        data object Done : Outcome()
        data object Closed : Outcome()
        data object NotDone : Outcome()
        class Refused(val info: ChatErrorInfo) : Outcome()
        class SendFailed(val cause: Throwable) : Outcome()
    }

    /** The end of [turn] as the server said it (null = not about us, or not the end yet). */
    private fun outcomeOf(m: ServerMessage, turn: String): Outcome? = when (m) {
        is ServerMessage.Done -> if (m.turnId == turn) Outcome.Done else null
        is ServerMessage.TurnState -> when {
            m.turnId != null && m.turnId != turn -> null
            m.toStatus().streaming -> null                       // it runs: its end follows
            m.status == "done" -> Outcome.Done
            else -> Outcome.NotDone
        }
        is ServerMessage.Error -> when {
            m.turnId != null && m.turnId != turn -> null
            WsProtocol.isRestart(m.code) -> Outcome.Closed       // the server is restarting: not a verdict
            else -> Outcome.Refused(ChatErrorKinds.ofFrame(m.code))
        }
        else -> null
    }

    private fun delivered(turn: String, cid: String, draftKey: String?): Step {
        store.remove(turn)
        _reachable.value = true
        publish()
        listener?.settled(cid, draftKey)
        return Step.DONE
    }

    private fun failed(turn: String, e: Throwable, back: PendingState): Step = failedInfo(turn, ChatErrorKinds.of(e), back)

    private fun failedInfo(turn: String, info: ChatErrorInfo, back: PendingState): Step {
        val m = store.all().firstOrNull { it.turnId == turn } ?: return Step.DONE
        val waitingHelps = info.kind in NETWORKISH || (info.retry && m.attempts < MAX_AUTO_TRIES)
        if (info.kind in NETWORKISH) _reachable.value = false
        store.update(turn) {
            if (waitingHelps) it.copy(state = back, errorKind = info.kind.name, errorCode = info.code)
            else it.copy(state = PendingState.FAILED, errorKind = info.kind.name, errorCode = info.code)
        }
        publish()
        return if (waitingHelps) Step.RETRY else Step.FAILED
    }

    companion object {
        /** Failures after which waiting more is pointless unless it is the network that is missing. */
        const val MAX_AUTO_TRIES = 5
        private val NETWORKISH = setOf(ChatErrorKind.NETWORK, ChatErrorKind.NETWORK_VPN, ChatErrorKind.DNS, ChatErrorKind.TIMEOUT)
    }
}

/**
 * What a host gives ERI Chat to work offline: where the queue of the active profile is kept ([kv], by [profileId], so one profile's
 * messages are never sent to another's server) and the offline copy ([cache], also of that profile only).
 */
class OfflineStores(val profileId: String, val kv: io.github.enricof64.eri.shared.profile.KeyValueStorage, val cache: ChatCache?)
