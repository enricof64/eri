// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.chat.data.ChatCache
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.shared.history.ConversationListPage
import io.github.enricof64.eri.shared.history.ConversationPage
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.launch

/**
 * Temporary mode of the conversation view model (SPEC §713, plan «chat temporanea completa», block B1).
 *
 * A temporary chat runs in the SAME view model as every chat, with every persistence cut: the dependencies that save something are
 * replaced here by ones that cannot. They are not «ignored»: a [ConversationViewModel] built with `temporaryMode = true` REFUSES to
 * be constructed with any other store ([requireTemporaryDeps]), so a new code path cannot reach a real one by accident.
 * `TemporaryPersistenceGuardTest` (JVM) makes a new constructor parameter fail until its decision is written down.
 */

/** A [ChatCache] that keeps nothing (P2). */
class NoSaveChatCache : ChatCache {
    override suspend fun saveList(key: String, page: ConversationListPage) = Unit
    override suspend fun loadList(key: String): ConversationListPage? = null
    override suspend fun savePage(page: ConversationPage) = Unit
    override suspend fun loadPage(conversationId: String): ConversationPage? = null
    override suspend fun remove(conversationId: String) = Unit
    override suspend fun clear() = Unit
}

/** An [OutboxStore] that keeps nothing (P3): a message that cannot be sent goes back to the field, never to a queue. */
class NoSaveOutbox : OutboxStore {
    override fun load(): List<OutboxEntry> = emptyList()
    override fun save(entries: List<OutboxEntry>) = Unit
}

/** The «show thinking» preference of the normal chat, read once and never written back (P5). */
class ReadOnlyChatPrefs(private val inherited: Boolean?) : ChatPrefsStore {
    override fun showThinking(): Boolean? = inherited
    override fun setShowThinking(on: Boolean) = Unit
}

/** The model picked in THIS temporary chat, in memory, shared with nobody (P5-bis). */
class InMemoryModelChoice : ModelChoiceStore {
    private val picked = mutableMapOf<String, String?>()
    override fun get(conversationId: String): String? = picked[conversationId]
    override fun set(conversationId: String, model: String?) { picked[conversationId] = model }
}

/** Raised by every archive call a temporary chat must never make (P1). */
class TemporaryUnsupported(what: String) : UnsupportedOperationException("a temporary chat has no $what")

/**
 * The history API of a temporary chat (P1): there is no archive. Only [chatPrefs] reads through (the person's defaults for a new
 * chat), and [setChatPrefs] writes NOTHING. Every other call throws [TemporaryUnsupported]; [reads] counts nothing: the tests give
 * [real] a spy and check it was not touched.
 */
class EphemeralSource(private val real: HistorySource) : HistorySource {
    private fun no(what: String): Nothing = throw TemporaryUnsupported(what)

    override suspend fun chatPrefs() = real.chatPrefs()
    override suspend fun setChatPrefs(prefs: io.github.enricof64.eri.shared.history.ChatPrefs) = prefs

    override suspend fun projects(scope: io.github.enricof64.eri.shared.history.ConversationScope): List<io.github.enricof64.eri.shared.history.HistoryProject> = no("projects")
    override suspend fun createProject(body: io.github.enricof64.eri.shared.history.ProjectCreate): io.github.enricof64.eri.shared.history.HistoryProject = no("projects")
    override suspend fun updateProject(id: String, body: io.github.enricof64.eri.shared.history.ProjectPatch): io.github.enricof64.eri.shared.history.HistoryProject = no("projects")
    override suspend fun deleteProject(id: String): Unit = no("projects")
    override suspend fun conversations(query: io.github.enricof64.eri.shared.net.ConversationQuery): ConversationListPage = no("archive")
    override suspend fun categories(scope: io.github.enricof64.eri.shared.history.ConversationScope, archived: Boolean): io.github.enricof64.eri.shared.history.CategoryCounts? = no("archive")
    override suspend fun conversation(id: String, beforeSeq: Int?, limit: Int): ConversationPage = no("archive")
    override suspend fun messages(id: String, beforeSeq: Int?, limit: Int): io.github.enricof64.eri.shared.history.MessagePage = no("archive")
    override suspend fun createConversation(body: io.github.enricof64.eri.shared.history.ConversationCreate): io.github.enricof64.eri.shared.history.HistoryConversation = no("conversation to create")
    override suspend fun patchConversation(id: String, patch: io.github.enricof64.eri.shared.history.ConversationPatch): io.github.enricof64.eri.shared.history.HistoryConversation = no("conversation to change")
    override suspend fun deleteConversation(id: String): Unit = no("conversation to delete")
    override suspend fun regenerate(id: String, model: String?, thinking: Boolean?, reasoningLevel: String?): io.github.enricof64.eri.shared.history.RegenerateResponse = no("stored messages")
    override suspend fun switchBranch(id: String, messageId: String): ConversationPage = no("stored branches")
    override suspend fun promote(id: String, body: io.github.enricof64.eri.shared.history.PromoteRequest): io.github.enricof64.eri.shared.history.PromoteResponse = no("conversation to promote")
    override suspend fun exportMarkdown(id: String): String = no("stored conversation to export")
    override suspend fun turnState(id: String): io.github.enricof64.eri.shared.history.TurnStatus = no("turn to reattach")
    override suspend fun appendOfflineTurns(id: String, body: io.github.enricof64.eri.shared.history.OfflineTurnsRequest): io.github.enricof64.eri.shared.history.OfflineTurnsResponse = no("offline turns")
}

/** What a temporary view model is built from (the parent keeps its own, untouched). */
internal fun ConversationViewModel.temporaryDeps(): TemporaryDeps = TemporaryDeps(
    source = EphemeralSource(source), cache = NoSaveChatCache(), bus = ConversationBus(), outbox = NoSaveOutbox(),
    reasoning = MemoryReasoningStore(), prefs = ReadOnlyChatPrefs(showThinking.value), choice = InMemoryModelChoice())

internal class TemporaryDeps(
    val source: HistorySource, val cache: ChatCache, val bus: ConversationBus, val outbox: OutboxStore,
    val reasoning: ReasoningStore, val prefs: ChatPrefsStore, val choice: ModelChoiceStore,
)

/**
 * A view model for ONE temporary chat, from this one's connection factory and strings and nothing else. No offline route, no queue,
 * no phone tools yet (blocks B8/S2), no approvals yet (S1/B7).
 */
fun ConversationViewModel.newTemporaryViewModel(scope: kotlinx.coroutines.CoroutineScope? = null): ConversationViewModel {
    val d = temporaryDeps()
    return ConversationViewModel(
        source = d.source, cache = d.cache, bus = d.bus, connect = connect, hello = hello, readAttachment = readAttachment,
        reasoningModel = reasoningModel, texts = texts, describe = describe, offline = null, reasoningStore = d.reasoning,
        models = models, phoneTimer = phoneTimer, clockHost = null, phoneLocation = phoneLocation, hostActions = hostActions, chatPrefsStore = d.prefs, outboxStore = d.outbox, offlineQueue = null, scope = scope, nowMs = nowMs, newTurnId = newTurnId,
        releaseAttachments = releaseAttachments, choiceStore = d.choice, temporaryMode = true,
    )
}

/** Fail fast: a temporary view model built with a store that saves is a bug, in a test or in production. */
internal fun requireTemporaryDeps(
    source: HistorySource, cache: ChatCache, outbox: OutboxStore, prefs: ChatPrefsStore, choice: ModelChoiceStore?, offline: Any?, queue: Any?,
) {
    require(source is EphemeralSource) { "temporary chat: the history source must be EphemeralSource" }
    require(cache is NoSaveChatCache) { "temporary chat: the cache must be NoSaveChatCache" }
    require(outbox is NoSaveOutbox) { "temporary chat: the outbox must be NoSaveOutbox" }
    require(prefs is ReadOnlyChatPrefs) { "temporary chat: the preferences must be read-only" }
    require(choice is InMemoryModelChoice) { "temporary chat: the model choice must be in memory only" }
    require(offline == null && queue == null) { "temporary chat: no offline route, no queue" }
}

// ── B2: the transport of a temporary view model (SPEC §713) ─────────────────────────────────────────────────────────────

/** Where a temporary chat is: running, or over and why ([end]); [errorCode] is the server's code of a refusal. */
data class TemporaryStatus(
    val end: io.github.enricof64.eri.chat.temporary.TemporaryEnd? = null,
    val errorCode: String? = null,
) { val over: Boolean get() = end != null }

/** The server refused to open the temporary chat, or does not know it. Nothing was sent. */
class TemporaryRefused(val end: io.github.enricof64.eri.chat.temporary.TemporaryEnd, val code: String?) :
    RuntimeException("temporary chat not opened: $end $code")

/** What the server is told: a temporary chat, as ERI Chat, naming nothing stored (the resume id is the server's own, from `ready`). */
internal fun temporaryHello(
    base: io.github.enricof64.eri.shared.model.ClientMessage.Hello,
    deviceTools: List<io.github.enricof64.eri.shared.model.DeviceToolSpec> = emptyList(),
): io.github.enricof64.eri.shared.model.ClientMessage.Hello =
    base.copy(ephemeral = true, client = ConversationViewModel.CHAT_CLIENT, conversationId = null, spaceId = null,
        deviceTools = deviceTools, cards = null, partials = null, tts = false)

/** A phone action the server asked for in a temporary chat: nothing runs until the person says yes (plan B8). */
data class PhoneRequest(val id: String, val name: String, val summary: String, val args: kotlinx.serialization.json.JsonObject)

/** Asks the person; true = allowed. No answer in two minutes = no. */
internal suspend fun ConversationViewModel.askPhone(m: io.github.enricof64.eri.shared.model.ServerMessage.DeviceActionRequest): Boolean {
    val answer = kotlinx.coroutines.CompletableDeferred<Boolean>()
    phoneAnswer = answer
    _phoneRequest.value = PhoneRequest(m.id, m.name, m.confirmText ?: m.name, m.args)
    return try {
        kotlinx.coroutines.withTimeoutOrNull(120_000L) { answer.await() } ?: false
    } finally {
        _phoneRequest.value = null
        phoneAnswer = null
    }
}

/** The person's answer to [PhoneRequest] (the dialog's buttons). */
fun ConversationViewModel.answerPhoneRequest(allow: Boolean) { phoneAnswer?.complete(allow) }

/** Nothing is sent before `ready.ephemeral == true`: waits for it, or throws [TemporaryRefused]. */
internal suspend fun ConversationViewModel.awaitTemporaryReady() {
    val gate = tempReady ?: return
    kotlinx.coroutines.withTimeout(TEMPORARY_READY_TIMEOUT_MS) { gate.await() }
}

internal const val TEMPORARY_READY_TIMEOUT_MS = 15_000L

/** The server's `ready` (or an error before it) on a temporary connection. */
internal fun ConversationViewModel.onTemporaryReady(m: io.github.enricof64.eri.shared.model.ServerMessage.Ready) {
    if (m.ephemeral) {
        temporaryExpiry?.cancel(); temporaryLostAt = -1L
        tempReady?.complete(Unit)
    } else {
        // an older server ignores the flag and would SAVE this chat: say so, send nothing, close
        refuseTemporary(io.github.enricof64.eri.chat.temporary.TemporaryEnd.SERVER_CANNOT, null)
    }
}

internal fun ConversationViewModel.refuseTemporary(end: io.github.enricof64.eri.chat.temporary.TemporaryEnd, code: String?) {
    _temporaryStatus.value = TemporaryStatus(end, code)
    tempReady?.completeExceptionally(TemporaryRefused(end, code))
    val c = connection
    connection = null
    reader?.cancel()
    if (c != null) kotlinx.coroutines.MainScope().launch { runCatching { c.close() } }
}

/** The socket closed under a temporary chat: the messages stay, the same session is taken up again on the next use, within the window. */
internal fun ConversationViewModel.onTemporaryDropped() {
    if (_temporaryStatus.value.over) return
    if (temporaryLostAt < 0L) temporaryLostAt = nowMs()
    scheduleTemporaryExpiry(io.github.enricof64.eri.chat.temporary.TemporaryEnd.CONNECTION_LOST)
}

internal fun ConversationViewModel.scheduleTemporaryExpiry(why: io.github.enricof64.eri.chat.temporary.TemporaryEnd) {
    temporaryExpiry?.cancel()
    temporaryExpiry = viewModelScope.launch {
        kotlinx.coroutines.delay(io.github.enricof64.eri.chat.temporary.RECONNECT_WINDOW_MS)
        endTemporary(why)
    }
}

/** The person ends it, or the window ran out: the server is told to drop the session, the socket closes, the messages are wiped. */
fun ConversationViewModel.endTemporary(why: io.github.enricof64.eri.chat.temporary.TemporaryEnd = io.github.enricof64.eri.chat.temporary.TemporaryEnd.USER) {
    if (!temporaryMode || _temporaryStatus.value.over) return
    temporaryExpiry?.cancel()
    val c = connection
    connection = null
    reader?.cancel()
    _temporaryStatus.value = TemporaryStatus(why)
    sessionId = null
    _state.value = ConversationState()
    _attachments.value = emptyList(); _editing.value = null; _replyTo.value = null; _draft.value = null
    if (c != null) kotlinx.coroutines.MainScope().launch {
        if (why == io.github.enricof64.eri.chat.temporary.TemporaryEnd.USER) runCatching { c.send(io.github.enricof64.eri.shared.model.ClientMessage.EndSession) }
        runCatching { c.close() }
    }
}

/** The app is out of the foreground: five minutes, then it is over; back sooner, it goes on (and reconnects on the next use). */
internal fun ConversationViewModel.temporaryBackground() {
    if (temporaryLostAt < 0L) temporaryLostAt = nowMs()
    scheduleTemporaryExpiry(io.github.enricof64.eri.chat.temporary.TemporaryEnd.BACKGROUND)
}

internal fun ConversationViewModel.temporaryForeground() {
    if (_temporaryStatus.value.over) return
    if (temporaryLostAt >= 0L && nowMs() - temporaryLostAt > io.github.enricof64.eri.chat.temporary.RECONNECT_WINDOW_MS) {
        endTemporary(io.github.enricof64.eri.chat.temporary.TemporaryEnd.BACKGROUND); return
    }
    if (connection != null) { temporaryExpiry?.cancel(); temporaryLostAt = -1L }   // never lost: the window starts again at the next absence
}
