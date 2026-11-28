package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.chat.data.ChatCache
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.shared.history.ConversationListPage
import io.github.enricof64.eri.shared.history.ConversationPage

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
        models = models, chatPrefsStore = d.prefs, outboxStore = d.outbox, offlineQueue = null, scope = scope,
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
