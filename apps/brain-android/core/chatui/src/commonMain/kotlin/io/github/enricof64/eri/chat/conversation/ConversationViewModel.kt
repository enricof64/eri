package io.github.enricof64.eri.chat.conversation

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.AttachmentRules
import io.github.enricof64.eri.chat.data.ChatCache
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.ConversationChange
import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chat.offline.ChatRoute
import io.github.enricof64.eri.chat.offline.LocalAvailability
import io.github.enricof64.eri.chat.offline.LocalGenEvent
import io.github.enricof64.eri.chat.offline.OfflineChat
import io.github.enricof64.eri.chat.offline.OfflineRouter
import io.github.enricof64.eri.chat.offline.PendingSync
import io.github.enricof64.eri.chat.offline.PendingTurn
import io.github.enricof64.eri.chat.voice.VoiceChatSink
import io.github.enricof64.eri.shared.assist.voice.TurnOptions
import io.github.enricof64.eri.shared.localbrain.CacheSearchRequest
import io.github.enricof64.eri.shared.localbrain.LocalChatMessage
import io.github.enricof64.eri.shared.history.AgentTarget
import io.github.enricof64.eri.shared.history.ArtifactRef
import io.github.enricof64.eri.shared.history.AskAnswer
import io.github.enricof64.eri.shared.history.AskRequest
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.history.ConversationPatch
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.ProjectTarget
import io.github.enricof64.eri.shared.history.PromoteRequest
import io.github.enricof64.eri.shared.history.TurnStatus
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.TurnShare
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsProtocol
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import io.github.enricof64.eri.shared.net.Backoff
import io.github.enricof64.eri.shared.net.PendingActionResults
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.update
import io.github.enricof64.eri.chat.push.ChatFocus
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlin.uuid.ExperimentalUuidApi
import kotlin.uuid.Uuid

/** One-off things the screen does (share sheet, short message). */
sealed interface ConversationEvent {
    data class Share(val title: String, val text: String) : ConversationEvent
    data class Notice(val text: String) : ConversationEvent
    /** A turn stored a version of an artifact (SPEC §18.1): wide layouts open it next to the chat. */
    data class ArtifactStored(val artifact: ArtifactRef) : ConversationEvent
    /** A cited web page (or a Brain document's own app) to open in the browser (SPEC §37.1). */
    data class OpenUrl(val url: String) : ConversationEvent
}

/**
 * The open conversation: archive pages (§16.3), turns streamed over the Assist
 * WebSocket (§1.3) with `client: "chat"`, regenerate / edit / branches,
 * attachments (§13.1), and a read-only offline copy.
 *
 * One instance per profile; opening another conversation reuses the same
 * socket (every turn names its `conversation_id`).
 */
class ConversationViewModel(
    private val source: HistorySource,
    private val cache: ChatCache,
    private val bus: ConversationBus,
    /** Opens the Assist WebSocket with this hello (the real one: `AssistSocket.connect`). */
    private val connect: suspend (ClientMessage.Hello) -> AssistTransport,
    /** The app's hello; [CHAT_CLIENT] is enforced on top of it. */
    private val hello: (sessionId: String?) -> ClientMessage.Hello,
    /** Reads the bytes of a chosen file, off the main thread. */
    private val readAttachment: suspend (PendingAttachment) -> AttachmentBytes,
    /** Model asked for with the «Reason» toggle on, whoever answers (null = no toggle). */
    val reasoningModel: String?,
    private val texts: Texts,
    private val describe: (Throwable) -> String,
    /** Offline mode (SPEC §16.9): the phone's model lent by Second Brain, and the queue of offline turns. */
    private val offline: OfflineChat? = null,
    /** The «Reason» toggle of each conversation, kept on the device. */
    private val reasoningStore: ReasoningStore = MemoryReasoningStore(),
    /** The composer's model selector (P3); null = no selector. */
    private val models: ChatModelSource? = null,
    /**
     * «Approva»/«Nega» on an approval card shown in the conversation (SPEC §26.3):
     * `POST /v1/app/approvals/{id}` with the active profile. Null = cards are read-only.
     */
    private val decideApproval: (suspend (id: String, decision: String, nonce: String, remember: Boolean) -> ApprovalRequest)? = null,
    /** SPEC §157.3: the picture of an approval card (ERI's browser page). */
    private val approvalImageSource: (suspend (id: String) -> ByteArray)? = null,
    /** SPEC §312.2: a group decided in ONE call (`POST /v1/app/approvals/batch`); null = groups are not offered. */
    private val decideBatch: (suspend (io.github.enricof64.eri.shared.model.BatchRequest) -> io.github.enricof64.eri.shared.model.BatchResponse)? = null,
    /**
     * The phone's Clock timer (SPEC §33): declared in hello as the device tool
     * `set_timer`, so an in-chat timer also rings in the Clock app (one alarm
     * only). Returns null when set, else why not. Null = not declared.
     */
    private val phoneTimer: (suspend (seconds: Int, label: String?) -> String?)? = null,
    /**
     * SPEC §33.4: a `set_timer` that arrives while the app is in the background
     * (Android would drop the Clock intent silently) is deferred here and
     * started when the user comes back. Null = not deferred, only reported as
     * not set (the server then notifies the end).
     */
    private val clockHost: ClockTimerHost? = null,
    /** The device copy of the user's chat preferences (SPEC §37.3). */
    private val chatPrefsStore: ChatPrefsStore = MemoryChatPrefsStore(),
    /**
     * SPEC §40: the phone's position (`current_location`), declared in hello.
     * The server asks for it itself (weather, nearby_places, location) and
     * never shows it to the model. Null = not declared.
     */
    private val phoneLocation: DeviceTool? = null,
    /**
     * SPEC §16.8.1: messages sent but not yet stored by the server, on the
     * device, re-sent when a reload shows the server never got them.
     */
    private val outboxStore: OutboxStore = MemoryOutboxStore(),
    private val nowMs: () -> Long = { kotlin.time.Clock.System.now().toEpochMilliseconds() },
    /** [describe] with the action that failed («Invio del messaggio: …»); null = [describe]. */
    private val describeWhat: ((Throwable, io.github.enricof64.eri.shared.net.ChatErrorWhat) -> String)? = null,
) : ViewModel() {

    private fun say(e: Throwable, what: io.github.enricof64.eri.shared.net.ChatErrorWhat): String = describeWhat?.invoke(e, what) ?: describe(e)

    /** [errorText]: a server error code said in the user's language (e.g. `models.budget_exceeded`), null = the server's message. */
    data class Texts(
        val connectionLost: String,
        val unsupportedDeviceAction: String,
        val offlineCopy: String,
        val errorText: (code: String) -> String? = { null },
        /** A running answer could not be reconnected to (shown with «Retry»). */
        val reconnectFailed: String = connectionLost,
        /** SPEC §217: a server restart cut the turn (shown with «Retry», which sends it again with the same turn id). */
        val interrupted: String = reconnectFailed,
        /** A cited Brain document could not be opened (SPEC §37.1); blank = the error itself. */
        val sourceUnavailable: String = "",
        /** A message the server never got is back in the composer (SPEC §16.8.1); blank = no notice. */
        val notDelivered: String = "",
        /** SPEC §350: the quoted message is gone (404 `history.reply_not_found`); blank = the server's message. */
        val replyNotFound: String = "",
    )

    private val _state = MutableStateFlow(ConversationState())
    val state: StateFlow<ConversationState> = _state.asStateFlow()

    /** The conversation the person tapped last: any answer for another id is dropped. */
    private var target: String? = null

    /** The last conversations shown (newest 8), as they were on screen: reopening one has its messages in the first frame. */
    private val snapshots = SnapshotLru(8)

    /** Remembers [s] for a quick reopen, unless it is mid-turn, offline or half-loaded. */
    private fun remember(s: ConversationState) {
        val c = s.conversation ?: return
        if (s.busy || s.offlineCopy || s.loading || s.error != null || s.messages.isEmpty() || s.messages.any { it.local }) return
        snapshots[c.id] = s
    }

    /** The phase of the conversation tapped last (see [OpenPhase]). */
    fun openPhase(state: ConversationState = _state.value): OpenPhase? = OpenPhase.of(target, state)

    private val _attachments = MutableStateFlow<List<PendingAttachment>>(emptyList())
    val attachments: StateFlow<List<PendingAttachment>> = _attachments.asStateFlow()

    /** The user message being edited (its text is in the composer). */
    private val _editing = MutableStateFlow<UiMessage?>(null)
    val editing: StateFlow<UiMessage?> = _editing.asStateFlow()

    /** SPEC §350: the message the next turn answers (the composer's chip) and the conversation it was chosen in. */
    data class ReplyDraft(val conversationId: String, val quote: io.github.enricof64.eri.shared.history.ReplyRef)

    private val _replyTo = MutableStateFlow<ReplyDraft?>(null)
    val replyTo: StateFlow<ReplyDraft?> = _replyTo.asStateFlow()

    /** The bubble flashing after a tap on a quote (SPEC §350.3, ~1.5 s); null = none. */
    private val _highlight = MutableStateFlow<String?>(null)
    val highlight: StateFlow<String?> = _highlight.asStateFlow()

    /** Text another app put in the composer (ERI Note: «ask about this note»); the user sends it. */
    private val _draft = MutableStateFlow<String?>(null)
    val draft: StateFlow<String?> = _draft.asStateFlow()

    private val _reasoning = MutableStateFlow(false)
    val reasoning: StateFlow<Boolean> = _reasoning.asStateFlow()

    private val _reasoningLevel = MutableStateFlow<String?>(null)
    /** The reasoning level chosen for the open conversation / new chat (null = the model's default). */
    val reasoningLevel: StateFlow<String?> = _reasoningLevel.asStateFlow()

    /**
     * The «Deep Search» toggle (SPEC §29.1): ON = the next message is sent as a
     * deep research. One-shot: it turns itself off once that message is sent,
     * and on opening another chat — a research is a long background job, the
     * follow-ups about its report are normal turns.
     */
    private val _deepSearch = MutableStateFlow(false)
    val deepSearch: StateFlow<Boolean> = _deepSearch.asStateFlow()

    /** Approval cards of the open conversation (SPEC §26.3). */
    private val _approvals = MutableStateFlow(InlineApprovalsUi())
    val approvals: StateFlow<InlineApprovalsUi> = _approvals.asStateFlow()

    /** Show the «Ragionamento» block (SPEC §37.3): the user's preference, cached on the device. */
    private val _showThinking = MutableStateFlow(chatPrefsStore.showThinking() ?: true)
    val showThinking: StateFlow<Boolean> = _showThinking.asStateFlow()

    /** SPEC §312.5b: the `animations` preference (`playful` | `calm` | `off`; null = playful), set on the web, read here. */
    private val _animations = MutableStateFlow<String?>(null)
    val animations: StateFlow<String?> = _animations.asStateFlow()

    /** The cited Brain document being shown (SPEC §37.1); null = none. */
    private val _sourcePreview = MutableStateFlow<SourcePreview?>(null)
    val sourcePreview: StateFlow<SourcePreview?> = _sourcePreview.asStateFlow()
    private var previewJob: Job? = null

    /** SPEC §156: the cited document's original PDF shown in the app at its page; null = none. */
    private val _pdfView = MutableStateFlow<PdfView?>(null)
    val pdfView: StateFlow<PdfView?> = _pdfView.asStateFlow()
    private var pdfJob: Job? = null

    private val _modelChoice = MutableStateFlow(ModelChoiceState())
    val modelChoice: StateFlow<ModelChoiceState> = _modelChoice.asStateFlow()

    /** SPEC §37.3: the person's defaults for NEW chats (reasoning, level, model), from the server. */
    private var chatDefaults: io.github.enricof64.eri.shared.history.ChatPrefs? = null
    /** A new chat is on screen (not an opened conversation) … */
    private var inNewChat = true
    /** … and the person changed its toggles/model: the defaults no longer apply. */
    private var touchedNewChat = false

    /** The «Ragiona» and level chips above the composer (SPEC §37.3.1). */
    val thinkingUi: StateFlow<ThinkingUi> = combine(_modelChoice, _reasoning, _reasoningLevel) { mc, r, l ->
        ChatModels.thinkingUi(mc, r, l, reasoningModel)
    }.stateIn(viewModelScope, SharingStarted.Eagerly, ThinkingUi())
    /** The phone model's own name, as ERI Brain reports it (for the label stored with its answers). */
    private var localModelName: String? = null
    /** Conversations (or [ChatModels.NEW_CHAT]) where a paid model was confirmed: asked once each. */
    private var paidConfirmed: Set<String> = emptySet()

    private val _events = MutableSharedFlow<ConversationEvent>(extraBufferCapacity = 8, onBufferOverflow = BufferOverflow.DROP_OLDEST)
    val events: SharedFlow<ConversationEvent> = _events.asSharedFlow()

    private val connectLock = Mutex()
    private var connection: AssistTransport? = null
    private var reader: Job? = null
    private var sessionId: String? = null
    private var loadJob: Job? = null
    private var reattachJob: Job? = null
    private var localJob: Job? = null
    private var regenJob: Job? = null
    /**
     * SPEC §217/§219: the phone's answers to the server's `device_action`s that may not have
     * reached it (the socket died with the answer in it, or the server restarted first). They
     * are sent again on the next connection, BEFORE `attach`, keyed by the action's `id`
     * (what the server's `suspended.claim` looks up, not the `turn_id`); the turn's end forgets them.
     */
    private val pendingResults = PendingActionResults()
    /** Results were sent again on this connection: an `action.unexpected` that follows is the answer to that, not a failed turn. */
    private var resentResults = false
    /** The server said it restarts (`error server.restarting` / close 1012): reattach longer, with jitter. */
    private var restartNoticed = false
    private val restartBackoff = Backoff()
    /**
     * SPEC §217: the turn a restart cut, found by `turn_state` (`error: interrupted`) among the messages the
     * outbox still holds. «Retry» sends it again with the SAME turn id and exactly the same text (§218.2).
     */
    private var interruptedEntry: OutboxEntry? = null
    /**
     * The app is on screen ([onForeground] / [onBackground]). In the background
     * a detached turn is left alone: the server notifies its answer only when
     * no client is attached (SPEC §16.8), and the phone may not reach the
     * network anyway — failures there must not end in an error.
     */
    private var inForeground = true
    /** Last reachability reported by [onConnectivity]. */
    private var networkUp = true
    private val canReconnectNow: Boolean get() = inForeground && networkUp
    private val pendingSync = offline?.let { PendingSync(source, it.queue) }

    init {
        // what is on screen, for the notifications (push/ChatFocus): no system
        // notification for this conversation, and opening it clears the one shown
        viewModelScope.launch {
            _state.map { s -> s.conversation?.id?.takeUnless { it.startsWith(PendingTurn.LOCAL_PREFIX) } }
                .distinctUntilChanged()
                .collect { ChatFocus.focus.setViewing(it) }
        }
        // a push about this conversation that was not shown: reload it
        viewModelScope.launch {
            ChatFocus.refresh.collect { cid -> if (_state.value.conversation?.id == cid) open(cid, refresh = true) }
        }
        loadModels()
        loadChatPrefs()
        // «Sul telefono» picked or not: where the next turn goes, and what the composer says
        viewModelScope.launch {
            _modelChoice.collect { mc -> if (_state.value.phonePick != mc.phoneSelected) _state.update { it.copy(phonePick = mc.phoneSelected) } }
        }
        viewModelScope.launch {
            bus.changes.collect { ch ->
                val cur = _state.value.conversation ?: return@collect
                when (ch) {
                    is ConversationChange.Updated -> if (ch.conversation.id == cur.id) _state.update { it.copy(conversation = ch.conversation) }
                    is ConversationChange.Deleted -> if (ch.id == cur.id) newChat()
                }
            }
        }
    }

    // ── opening ─────────────────────────────────────────────────────────────

    /**
     * Opens a conversation of the archive (deep link, list tap). [refresh]: the
     * request comes from outside (deep link, notification, another app that
     * just added turns), so the conversation already on screen is reloaded too.
     */
    /**
     * Opens [id]. [hint] is the row that was tapped (the history list has it): it seeds
     * the header (title, agent, flags) so the first frame already has the final metrics.
     * What was open before is dropped synchronously; late answers for any other id are ignored.
     */
    fun open(id: String, refresh: Boolean = false, hint: HistoryConversation? = null) {
        inNewChat = false
        pendingShare = null
        val cur = _state.value
        if (cur.conversation?.id == id && !cur.offlineCopy && cur.error == null) {
            // a notification of a turn that finished in the background: show the answer
            if (cur.reattaching || cur.lostTurnId != null || staleTurn(cur) || (refresh && !cur.busy && !cur.loading)) reload()
            return
        }
        target = id
        remember(cur)                       // what is on screen now comes back instantly
        reattachJob?.cancel()
        _editing.value = null
        _replyTo.value = null
        _highlight.value = null
        _attachments.value = emptyList()
        loadJob?.cancel()
        if (cur.conversation?.id != id) {
            _approvals.value = InlineApprovalsUi.cleared()
            sendView(id, visible = true)
        }
        val seeded = hint?.takeIf { it.id == id } ?: cur.conversation?.takeIf { it.id == id }
        val base = ConversationState(loading = true, conversation = seeded,
            offlineRoute = cur.offlineRoute, phonePick = _modelChoice.value.phoneSelected)
        val mem = snapshots[id]
        // opened before in this session: its messages are there in the very first frame
        _state.value = if (mem != null) base.copy(conversation = seeded ?: mem.conversation, messages = mem.messages, hasMore = mem.hasMore,
            nextBeforeSeq = mem.nextBeforeSeq, context = mem.context, condensedAfterId = mem.condensedAfterId) else base
        OpenTrace.start("open $id seeded=${seeded != null} memory=${mem?.messages?.size ?: "-"}")
        if (cur.conversation?.id != id) {
            _reasoning.value = false
            _reasoningLevel.value = null
            _deepSearch.value = false
            resetModelChoice()
            refreshPaidTotal(id)
            // changed on another device meanwhile? (SPEC §37.3)
            loadChatPrefs()
            // the composer's reasoning row is right from the first frame, not after the page
            seeded?.let { restoreReasoning(it) }
        }
        loadJob = viewModelScope.launch {
            // the disk copy shows while the network answers (never over a page that is already there)
            val disk = if (mem == null) launch { showDiskCopy(id) } else null
            try {
                load(id, restoreReasoning = true)
            } finally {
                disk?.cancel()
            }
        }
    }

    private suspend fun showDiskCopy(id: String) {
        val page = runCatching { cache.loadPage(id) }.getOrNull() ?: return
        _state.update { s ->
            if (target == id && s.conversation?.id == id && s.loading && s.messages.isEmpty()) ConversationReducer.loaded(s, page).copy(loading = true) else s
        }
        OpenTrace.mark("disk copy ${page.messages.size} msgs")
    }

    /** Loads [id] again (retry after an error, back online). */
    fun reload() {
        val id = _state.value.conversation?.id ?: return
        target = id
        _state.update { it.copy(loading = true, error = null) }
        loadJob?.cancel()
        loadJob = viewModelScope.launch { load(id) }
    }

    /** [restoreReasoning]: the conversation is being opened, so its «Reason» toggle is restored. */
    private suspend fun load(id: String, restoreReasoning: Boolean = false) {
        if (id.startsWith(PendingTurn.LOCAL_PREFIX)) {
            _state.update { it.copy(loading = false) }
            return
        }
        try {
            val page = source.conversation(id, limit = HistorySource.PAGE_SIZE)
            if (target != id) return            // another conversation was tapped meanwhile
            _state.update { ConversationReducer.loaded(it, page) }
            remember(_state.value)
            OpenTrace.mark("network ${page.messages.size} msgs")
            if (restoreReasoning) restoreReasoning(page.conversation)
            runCatching { cache.savePage(page) }
            checkRunningTurn(id)
            // opened after the app was killed: a message it never got is sent again (SPEC §16.8.1)
            if (!_state.value.busy) settleOutbox(id)
            refreshPendingApprovals(id)
            // SPEC §153.1: what happens here from now on reaches this screen live
            watchLive(id)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            if (target != id) return
            val cached = if (e.isNetwork()) runCatching { cache.loadPage(id) }.getOrNull() else null
            if (cached != null) {
                _state.update { ConversationReducer.loaded(it, cached, offline = true) }
                if (restoreReasoning) restoreReasoning(cached.conversation)
            } else {
                _state.update { it.copy(loading = false, error = say(e, io.github.enricof64.eri.shared.net.ChatErrorWhat.OPEN)) }
            }
        }
    }

    private fun restoreReasoning(c: HistoryConversation) {
        _reasoning.value = ReasoningToggle.initial(c, reasoningStore.get(c.id), reasoningModel, supported = true)
        _reasoningLevel.value = reasoningStore.level(c.id) ?: chatDefaults?.reasoningLevel
    }

    private fun applyDefaults() {
        val d = chatDefaults ?: return
        if (!inNewChat || touchedNewChat || _state.value.conversation != null) return

        if (d.reasoningDefault == true) {
            val supported = reasoningModel != null || ChatModels.caps(_modelChoice.value)?.supportsThinking == true
            if (supported) _reasoning.value = true
        }
        d.reasoningLevel?.let { _reasoningLevel.value = it }

        if (d.defaultModel != null) {
            _modelChoice.update { it.copy(selected = ChatModels.validSelection(it.models, d.defaultModel, it.localModel)) }
        }
    }

    /** Older messages of the active branch (scrolling up). */
    fun loadOlder() {
        val s = _state.value
        val id = s.conversation?.id ?: return
        if (!s.hasMore || s.loadingOlder || s.offlineCopy) return
        _state.update { it.copy(loadingOlder = true) }
        viewModelScope.launch {
            try {
                val page = source.messages(id, s.nextBeforeSeq)
                _state.update { ConversationReducer.older(it, page) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loadingOlder = false) }
                _events.tryEmit(ConversationEvent.Notice(describe(e)))
            }
        }
    }

    /**
     * An empty new chat, optionally inside a project; the conversation is
     * created at the first message. It always starts with the plain assistant
     * (ERI), or with the project's default agent (SPEC §17): the agent picked
     * for a previous chat is never carried over. A chat with a given agent is
     * started on purpose from the agent gallery ([selectAgent] right after).
     */
    fun newChat(projectId: String? = null, projectAgentId: String? = null) {
        pendingShare = null
        loadJob?.cancel()
        target = null
        reattachJob?.cancel()
        _editing.value = null
        _replyTo.value = null
        _highlight.value = null
        _attachments.value = emptyList()
        _reasoning.value = false
        _reasoningLevel.value = null
        _deepSearch.value = false
        resetModelChoice()
        paidConfirmed = paidConfirmed - ChatModels.NEW_CHAT
        _approvals.value = InlineApprovalsUi.cleared()
        // no conversation on screen: approvals of the previous one go to the phone as a push
        sendView(null, visible = false)
        val agent = if (projectId != null && projectAgentId != null) projectAgentId else null
        _state.value = ConversationState(newChatProjectId = projectId, newChatAgentId = agent,
            newChatProjectAgentId = projectAgentId.takeIf { projectId != null }, offlineRoute = _state.value.offlineRoute, phonePick = _modelChoice.value.phoneSelected)
        inNewChat = true
        touchedNewChat = false
        applyDefaults()
        loadChatPrefs()        // changed on the web or in Impostazioni meanwhile
    }

    /** A new chat with [text] in the composer, not sent: the user adds the question and sends. */
    fun newChatWithDraft(text: String) {
        newChat()
        _draft.value = text
    }

    /**
     * A new chat handed over by the share sheet, a widget or a shortcut:
     * [agentId] answers (null = the assistant), [attachments] wait in the
     * composer. [sendNow] = sent right away (the user already wrote what to do);
     * otherwise [text] goes in the composer (possibly empty: the keyboard opens).
     */
    fun newChatWith(agentId: String?, text: String, attachments: List<PendingAttachment>, sendNow: Boolean,
                    share: TurnShare? = null) {
        newChat()
        if (agentId != null) selectAgent(agentId)
        addAttachments(attachments)
        if (sendNow && (text.isNotBlank() || attachments.isNotEmpty()) && sendShared(text, share)) return
        _draft.value = text
    }

    /**
     * SPEC §165: «Continua l'ultima» from the share sheet — opens [conversationId],
     * waits for it to load, then sends (or leaves in the composer) the shared
     * content there. A conversation that cannot be written in gets a new chat.
     */
    fun continueWith(conversationId: String, text: String, attachments: List<PendingAttachment>, sendNow: Boolean,
                     share: TurnShare? = null) {
        open(conversationId)
        viewModelScope.launch {
            loadJob?.join()
            val s = _state.value
            if (s.conversation?.id != conversationId || !s.canSend) {
                newChatWith(null, text, attachments, sendNow, share)
                return@launch
            }
            addAttachments(attachments)
            if (sendNow && (text.isNotBlank() || attachments.isNotEmpty()) && sendShared(text, share)) return@launch
            _draft.value = text
        }
    }

    /** The share mark rides on the next turn only (consumed by [sendTurn]). */
    private var pendingShare: TurnShare? = null

    private fun sendShared(text: String, share: TurnShare?): Boolean {
        pendingShare = share
        val sent = send(text)
        if (!sent && _modelChoice.value.confirm == null) pendingShare = null
        return sent
    }

    /** The composer took the draft. */
    fun draftConsumed() { _draft.value = null }

    /** Text for the composer of the open chat (SPEC §78: from Second Brain's Lavoro), never sent. */
    fun setDraft(text: String) { _draft.value = text }

    /**
     * Picks who answers (the top-bar selector): [agentId] null = the plain
     * assistant. A new chat just remembers it; an existing chat is updated on
     * the server (`PATCH agent_id`).
     */
    fun selectAgent(agentId: String?) {
        val s = _state.value
        if (s.conversation != null) {
            setAgent(agentId)
            return
        }
        val pick = agentId ?: if (s.newChatProjectAgentId != null) ConversationState.AGENT_NONE else null
        _state.update { it.copy(newChatAgentId = pick) }
    }

    /**
     * The folders linked to this chat only (SPEC §21.11): a new chat keeps
     * them until it is created with them; an existing one is updated on the
     * server. Its project's folders come on top and are edited in the project.
     */
    fun setFolders(folders: List<io.github.enricof64.eri.shared.history.KnowledgeFolder>) {
        val s = _state.value
        val c = s.conversation
        if (c == null) {
            _state.update { it.copy(newChatFolders = folders) }
            return
        }
        if (c.readOnly || s.offlineCopy || c.id.startsWith(PendingTurn.LOCAL_PREFIX)) return
        patch(ConversationPatch(knowledgeFolders = folders))
    }

    /** Changes the agent of the open conversation (SPEC §17); null = the plain assistant. */
    fun setAgent(agentId: String?) {
        val c = _state.value.conversation ?: return
        if (c.agentId == agentId || c.readOnly) return
        patch(ConversationPatch(agent = agentId?.let { AgentTarget.Use(it) } ?: AgentTarget.None))
    }

    // ── composing ───────────────────────────────────────────────────────────

    /** The «Reason» toggle: valid for any agent, remembered for the open conversation. */
    fun setReasoning(on: Boolean) {
        touchedNewChat = true
        _reasoning.value = on && (reasoningModel != null || ChatModels.caps(_modelChoice.value)?.supportsThinking == true)
        _state.value.conversation?.id?.takeUnless { it.startsWith(PendingTurn.LOCAL_PREFIX) }
            ?.let { reasoningStore.set(it, _reasoning.value) }
    }

    /** SPEC §123: one pick in the reasoning selector (`off`, `on` or a level). */
    fun setReasoningOption(option: String) {
        val (on, level) = ChatModels.pick(option)
        setReasoning(on)
        level?.let { setReasoningLevel(it) }
    }

    /** Set the reasoning level for this conversation. */
    fun setReasoningLevel(level: String) {
        touchedNewChat = true
        _reasoningLevel.value = level
        _state.value.conversation?.id?.takeUnless { it.startsWith(PendingTurn.LOCAL_PREFIX) }
            ?.let { reasoningStore.setLevel(it, level) }
    }

    /** The «Deep Search» toggle: for the next message only (see [deepSearch]). */
    fun setDeepSearch(on: Boolean) { _deepSearch.value = on }

    fun addAttachments(items: List<PendingAttachment>) {
        _attachments.update { cur -> (cur + items.filter { n -> cur.none { it.uri == n.uri } }).take(AttachmentRules.MAX_FILES) }
    }

    fun removeAttachment(id: String) { _attachments.update { l -> l.filterNot { it.id == id } } }

    fun startEdit(m: UiMessage) {
        if (m.role == Role.USER && !m.local && _state.value.canSend) { _replyTo.value = null; _editing.value = m }
    }

    fun cancelEdit() { _editing.value = null }

    /** SPEC §350: «Rispondi» on [m] — the composer shows its quote; the next turn carries `reply_to`. */
    fun startReply(m: UiMessage) {
        val s = _state.value
        if (!ReplyQuote.canReply(s, m, editing = _editing.value != null)) return
        val cid = s.conversation?.id ?: return
        _replyTo.value = ReplyDraft(cid, ReplyQuote.chipOf(m))
    }

    fun cancelReply() { _replyTo.value = null }

    /**
     * Tap on a quote (SPEC §350.3): the quoted message is brought on screen, earlier pages loaded until it is there,
     * then it flashes for ~1.5 s. [onFound] gets its index in the list (the pane scrolls); [onMissing] is called when it
     * is not on this branch (a notice).
     */
    fun revealQuoted(id: String, onFound: (index: Int) -> Unit, onMissing: () -> Unit) {
        revealJob?.cancel()
        revealJob = viewModelScope.launch {
            repeat(MAX_REVEAL_PAGES) {
                when (val w = ReplyQuote.locate(_state.value, id)) {
                    is ReplyQuote.Where.Found -> {
                        onFound(w.index)
                        _highlight.value = id
                        delay(HIGHLIGHT_MS)
                        if (_highlight.value == id) _highlight.value = null
                        return@launch
                    }
                    ReplyQuote.Where.Missing -> { onMissing(); return@launch }
                    ReplyQuote.Where.LoadMore -> {
                        val before = _state.value.messages.size
                        loadOlder()
                        // one page at a time: wait for it to land (or fail) before looking again
                        withTimeoutOrNull(REVEAL_PAGE_TIMEOUT_MS) { _state.first { !it.loadingOlder && (it.messages.size != before || !it.hasMore) } }
                            ?: run { onMissing(); return@launch }
                    }
                }
            }
            onMissing()
        }
    }

    private var revealJob: Job? = null

    /**
     * Sends a turn (or the edited question). Returns false if nothing was sent:
     * also when a paid model needs the user's confirmation first ([modelChoice]
     * `confirm`; the text stays in the composer until it is confirmed).
     */
    fun send(text: String): Boolean {
        if (text.isBlank() && _attachments.value.isEmpty()) return false
        val paid = paidToConfirm()
        if (paid != null && _state.value.canSend && !_state.value.busy && !_state.value.local) {
            _modelChoice.update { it.copy(confirm = PaidConfirm(paid, text = text)) }
            return false
        }
        return sendTurn(text, null)
    }

    // ── citations and the reasoning block (SPEC §37) ────────────────────────

    /** The user's chat preferences from the server; a failure (offline, older server) keeps the cached ones. */
    fun loadChatPrefs() {
        viewModelScope.launch {
            val prefs = try {
                source.chatPrefs()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                return@launch
            }
            _showThinking.value = prefs.showThinking
            chatPrefsStore.setShowThinking(prefs.showThinking)
            _animations.value = prefs.animations

            chatDefaults = prefs
            // once: the level this phone used to keep per conversation becomes the person's default
            val levelToMigrate = io.github.enricof64.eri.chat.settings.ReasoningMigration.levelToMigrate(
                prefs, reasoningStore.levelMigrated(), reasoningStore.allLevels()
            )
            if (levelToMigrate != null) {
                try {
                    val saved = source.setChatPrefs(
                        io.github.enricof64.eri.shared.history.ChatPrefs(
                            showThinking = prefs.showThinking,
                            reasoningLevel = levelToMigrate
                        )
                    )
                    reasoningStore.setLevelMigrated()
                    chatDefaults = saved
                } catch (e: CancellationException) {
                    throw e
                } catch (_: Exception) {
                    // not marked: tried again next time
                }
            } else if (prefs.reasoningDefault != null) {
                // a server that knows the field: nothing (more) to move. An older one: wait for it.
                reasoningStore.setLevelMigrated()
            }

            applyDefaults()
        }
    }

    /** «Mostra il ragionamento»: applied at once, then stored on the server (undone if that fails). */
    fun setShowThinking(on: Boolean) {
        val before = _showThinking.value
        if (before == on) return
        _showThinking.value = on
        chatPrefsStore.setShowThinking(on)
        viewModelScope.launch {
            try {
                val saved = source.setChatPrefs(io.github.enricof64.eri.shared.history.ChatPrefs(showThinking = on))
                _showThinking.value = saved.showThinking
                chatPrefsStore.setShowThinking(saved.showThinking)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _showThinking.value = before
                chatPrefsStore.setShowThinking(before)
                _events.tryEmit(ConversationEvent.Notice(describe(e)))
            }
        }
    }

    /**
     * A source chip or an inline `[n]` was tapped (SPEC §37.1): a web page opens
     * in the browser; a Brain document is fetched and shown in a sheet, and if
     * that fails its own app opens ([io.github.enricof64.eri.shared.history.ChatSource.link]) or a notice says why.
     */
    fun openSource(s: io.github.enricof64.eri.shared.history.ChatSource) {
        when (val a = ChatSources.action(s)) {
            is SourceAction.OpenUrl -> _events.tryEmit(ConversationEvent.OpenUrl(a.url))
            SourceAction.None -> _events.tryEmit(ConversationEvent.Notice(texts.sourceUnavailable.ifBlank { s.title }))
            is SourceAction.OpenDocument -> {
                previewJob?.cancel()
                val preview = SourcePreview(s)
                _sourcePreview.value = preview
                previewJob = viewModelScope.launch {
                    try {
                        val d = source.document(a.docId, a.userId)
                        // SPEC §153.3: open at the passage the answer used
                        val at = ChatSources.locate(d, s)
                        _sourcePreview.update { cur ->
                            if (cur?.source != s) cur else cur.copy(
                                loading = false,
                                title = d.title?.ifBlank { null } ?: s.title,
                                text = at.text,
                                link = cur.link ?: d.link?.takeIf { ChatSources.isWebUrl(it) },
                                hitStart = at.hitStart,
                                hitEnd = at.hitEnd,
                                atQuote = at.atQuote,
                                page = ChatSources.effectivePage(s, at),
                                fileUrl = ChatSources.fileUrl(d.fileUrl),
                            )
                        }
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        _sourcePreview.update { cur -> if (cur?.source == s) null else cur }
                        val link = preview.link
                        if (link != null) _events.tryEmit(ConversationEvent.OpenUrl(link))
                        else _events.tryEmit(ConversationEvent.Notice(texts.sourceUnavailable.ifBlank { describe(e) }))
                    }
                }
            }
        }
    }

    fun closeSourcePreview() {
        previewJob?.cancel()
        _sourcePreview.value = null
    }

    /**
     * SPEC §156: «Apri il PDF a p. N» — the original file is downloaded (token
     * in the header) and shown in the app at the page of the passage. Above
     * [PDF_MAX_BYTES] or on an error, a notice; the text preview stays open.
     */
    fun openPdf() {
        val p = _sourcePreview.value ?: return
        val url = p.fileUrl ?: return
        pdfJob?.cancel()
        val title = p.title.ifBlank { p.source.title }
        _pdfView.value = PdfView(title, p.page)
        pdfJob = viewModelScope.launch {
            try {
                val bytes = source.documentFile(url)
                if (bytes.size > PDF_MAX_BYTES) throw IllegalStateException("PDF too large")
                _pdfView.update { cur -> if (cur == null) null else PdfView(cur.title, cur.page, loading = false, bytes = bytes) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _pdfView.value = null
                _events.tryEmit(ConversationEvent.Notice(texts.sourceUnavailable.ifBlank { describe(e) }))
            }
        }
    }

    fun closePdf() {
        pdfJob?.cancel()
        _pdfView.value = null
    }

    // ── model choice (P3) ───────────────────────────────────────────────────

    /** The chat models of the registry, for the selector; a failure leaves it hidden (the phone's model may still be offered). */
    fun loadModels() {
        refreshLocalModel()
        val src = models ?: return
        viewModelScope.launch {
            val modelList = try {
                src.chatModelList()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                return@launch
            }
            _modelChoice.update { it.copy(models = modelList.results, auto = modelList.auto, defaultModel = modelList.defaultModel, selected = ChatModels.validSelection(modelList.results, it.selected, it.localModel)) }
            applyDefaults()
        }
    }

    /**
     * Whether the phone's model (ERI Brain's, the one the pill uses) is downloaded
     * and loadable: only then is «Sul telefono» offered. Asked again on coming
     * back to the app (the model may have been downloaded meanwhile) and on
     * connectivity changes.
     */
    fun refreshLocalModel() {
        val o = offline ?: return
        viewModelScope.launch {
            val ready = runCatching { o.brain.availability() }.getOrNull() as? LocalAvailability.Ready
            localModelName = ready?.status?.modelName?.takeIf { it.isNotBlank() }
            val name = ready?.let { localModelName ?: o.texts.localModelName }
            _modelChoice.update { it.copy(localModel = name, selected = ChatModels.validSelection(it.models, it.selected, name)) }
        }
    }

    /** [id] null = «Automatico»; [ChatModels.PHONE] = the phone's model. */
    fun selectModel(id: String?) {
        touchedNewChat = true
        _modelChoice.update { it.copy(selected = ChatModels.validSelection(it.models, id, it.localModel)) }
    }

    /** The user accepted the paid model: the pending turn goes, and this conversation is not asked again. */
    fun confirmPaid() {
        val c = _modelChoice.value.confirm ?: return
        if (c.secondOpinion) {
            // not a turn on this model: nothing is remembered as «this chat uses it»
            _modelChoice.update { it.copy(confirm = null) }
            askSecondOpinion(c.model.id, confirmed = true)
            return
        }
        paidConfirmed = paidConfirmed + ChatModels.key(_state.value.conversation?.id)
        _modelChoice.update { it.copy(confirm = null) }
        when {
            c.regenerate != null -> regenerate(c.regenerate)
            c.text != null -> if (sendTurn(c.text, null)) _draft.value = "" // empties the composer
        }
    }

    fun dismissPaid() = _modelChoice.update { it.copy(confirm = null) }

    /**
     * SPEC §193.2: «Chiedi un secondo parere a …» — another model, an API model of the person's, gives an independent
     * opinion on this conversation, without changing the chat's model; the answer joins the chat labelled with its name.
     * Asks the paid confirmation first (the same dialog as a paid turn).
     */
    fun askSecondOpinion(modelId: String, confirmed: Boolean = false) {
        val s = _state.value
        val cid = s.conversation?.id ?: return
        if (s.offlineCopy || cid.startsWith(PendingTurn.LOCAL_PREFIX)) return
        val m = _modelChoice.value.models.firstOrNull { it.id == modelId && it.paid && it.available } ?: return
        if (!confirmed) {
            _modelChoice.update { it.copy(confirm = PaidConfirm(m, secondOpinion = true)) }
            return
        }
        _events.tryEmit(ConversationEvent.Notice(m.label.ifBlank { m.id } + " …"))
        viewModelScope.launch {
            try {
                source.secondOpinion(cid, modelId)
                reloadKeepingLive(cid)
                refreshPaidTotal(cid)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _events.tryEmit(ConversationEvent.Notice(describe(e)))
            }
        }
    }

    private fun paidToConfirm(): io.github.enricof64.eri.shared.history.CodeModelInfo? {
        val mc = _modelChoice.value
        return ChatModels.needsConfirmation(mc.models, mc.selected, paidConfirmed, ChatModels.key(_state.value.conversation?.id))
    }

    private fun resetModelChoice() = _modelChoice.update { it.copy(selected = null, confirm = null, total = null) }

    private fun refreshPaidTotal(cid: String) {
        val src = models ?: return
        if (cid.startsWith(PendingTurn.LOCAL_PREFIX) || _modelChoice.value.models.none { it.paid }) return
        viewModelScope.launch {
            val total = runCatching { src.paidUsage(cid).total }.getOrNull()
            if (_state.value.conversation?.id == cid || _state.value.conversation == null) {
                _modelChoice.update { it.copy(total = total?.takeIf { t -> t.amount > 0 }) }
            }
        }
    }

    /**
     * Answers a question card (SPEC §22): the next turn, with the structured
     * answer next to the same text the server writes for it. Attachments and an
     * edit in progress are left alone.
     */
    fun answerAsk(ask: AskRequest, draft: AskDraft): Boolean {
        val s = _state.value
        val m = s.messages.lastOrNull() ?: return false
        if (m.ask?.id != ask.id || !AskCards.answerable(s, m)) return false
        val answer = AskCards.answer(ask, draft)
        _editing.value = null
        return sendTurn(AskCards.text(answer), answer, withFiles = false)
    }

    private fun turnModel(): TurnModel = ChatModels.turnModel(_modelChoice.value, _reasoning.value, _reasoningLevel.value, reasoningModel)

    private fun sendTurn(text: String, askAnswer: AskAnswer?, withFiles: Boolean = true): Boolean {
        val clean = text.trim()
        val files = if (withFiles) _attachments.value else emptyList()
        val s = _state.value
        if ((clean.isEmpty() && files.isEmpty()) || s.busy || !s.canSend) return false
        // its page is still coming (the messages shown may be a copy): the turn would answer the wrong parent
        if (s.loading && s.conversation != null) return false
        // picked in the selector: the phone answers even with the server reachable (stored there right after)
        if (s.phonePick) return sendLocal(clean, files.isNotEmpty())
        when (s.offlineRoute) {
            ChatRoute.LOCAL_NOT_INSTALLED -> { offline?.let { _events.tryEmit(ConversationEvent.Notice(it.texts.notInstalled)) }; return false }
            ChatRoute.LOCAL_NO_MODEL -> { offline?.let { _events.tryEmit(ConversationEvent.Notice(it.texts.noModel)) }; return false }
            ChatRoute.LOCAL -> return sendLocal(clean, files.isNotEmpty())
            ChatRoute.SERVER, null -> Unit
        }
        val edit = _editing.value
        // SPEC §350: the quote of the composer's chip; never with an edit, a card answer, or (above) an offline/phone turn
        val reply = if (edit == null && askAnswer == null) _replyTo.value?.takeIf { it.conversationId == s.conversation?.id } else null
        val replyId = reply?.quote?.id
        _replyTo.value = null
        val turnId = newTurnUuid()
        // a question-card answer is never a research; the toggle waits for the next typed message
        val deep = _deepSearch.value && askAnswer == null && clean.isNotEmpty()
        val tm = turnModel()
        _state.update { ConversationReducer.userTurn(it, turnId, clean, files.map { f -> f.toHistory() }, editOf = edit?.id, deepResearch = deep,
            reasoning = tm.thinking == true || (tm.model != null && tm.model == reasoningModel), replyTo = reply?.quote) }
        if (withFiles) _attachments.value = emptyList()
        _editing.value = null
        if (deep) _deepSearch.value = false
        val parentId = edit?.let { ConversationReducer.editParent(it) }
        val mode = if (deep) ClientMessage.Text.MODE_DEEP_RESEARCH else null
        val share = pendingShare.also { pendingShare = null }
        viewModelScope.launch {
            try {
                val cid = ensureConversation()
                // kept until the conversation shows it (SPEC §16.8.1)
                outboxPut(OutboxEntry(turnId, cid, clean, parentId, tm.model, askAnswer, mode, tm.thinking, tm.reasoningLevel,
                    hadFiles = files.isNotEmpty(), sentAtMs = nowMs(), replyTo = replyId))
                val conn = connected()
                for (f in files) {
                    val bytes = readAttachment(f)
                    for (m in AttachmentRules.messages(turnId, bytes)) conn.send(m)
                }
                conn.send(
                    ClientMessage.Text(
                        turnId = turnId,
                        text = clean,
                        conversationId = cid,
                        parentId = parentId,
                        model = tm.model,
                        askAnswer = askAnswer,
                        mode = mode,
                        thinking = tm.thinking,
                        reasoningLevel = tm.reasoningLevel,
                        share = share,
                        replyTo = replyId,
                    ),
                )
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                dropConnection()
                outboxRemove(turnId)
                // The server cannot be reached: the same turn is answered on the phone (never on both).
                if (offline != null && isUnreachable(e) && edit == null && files.isEmpty() && fallBackToLocal()) {
                    localJob = currentCoroutineContext()[Job]
                    runLocal(turnId, clean)
                } else {
                    _state.update { ConversationReducer.fail(it, turnId, say(e, io.github.enricof64.eri.shared.net.ChatErrorWhat.SEND)) }
                    handBack(clean)
                }
            }
        }
        return true
    }

    // ── messages the server has not stored yet (SPEC §16.8.1) ───────────────

    private fun outboxPut(e: OutboxEntry) = outboxStore.save(Outbox.put(outboxStore.load(), e, nowMs()))

    private fun outboxRemove(turnId: String?) {
        if (turnId == null) return
        val all = outboxStore.load()
        if (all.any { it.turnId == turnId }) outboxStore.save(all.filterNot { it.turnId == turnId })
    }

    /** A message that will not be answered goes back in the composer, so it is never lost. */
    private fun handBack(text: String) {
        if (text.isBlank()) return
        _draft.value = text
        if (texts.notDelivered.isNotBlank()) _events.tryEmit(ConversationEvent.Notice(texts.notDelivered))
    }

    /**
     * After [cid] was reloaded from the server: a message of it still pending
     * here is either in the reloaded branch (stored: forgotten), or the server
     * never got it — a restart, a socket that died with the message in it —
     * and it is sent again with the same turn id (the server answers a turn
     * id it already has by attaching to it, never twice), or, when too old,
     * handed back in the composer. Before this, the reload just dropped it.
     */
    private fun settleOutbox(cid: String) {
        val entry = Outbox.of(outboxStore.load(), cid) ?: return
        val s = _state.value
        if (s.conversation?.id != cid || s.offlineCopy) return
        if (s.busy && s.turnId == entry.turnId) return       // still in flight here
        when (Outbox.decide(entry, s.messages, nowMs())) {
            OutboxAction.DELIVERED -> outboxRemove(entry.turnId)
            OutboxAction.RESEND -> resend(entry)
            OutboxAction.RESTORE -> {
                outboxRemove(entry.turnId)
                if (!s.busy) handBack(entry.text)
            }
        }
    }

    private fun resend(entry: OutboxEntry) {
        if (_state.value.busy) return                       // another turn runs: next reload
        pendingResults.clear()                              // the turn runs again from scratch: new action ids
        outboxPut(entry.copy(attempts = entry.attempts + 1))
        _state.update { ConversationReducer.resending(it, entry.turnId, entry.text) }
        viewModelScope.launch {
            try {
                connected().send(
                    ClientMessage.Text(
                        turnId = entry.turnId,
                        text = entry.text,
                        conversationId = entry.conversationId,
                        parentId = entry.parentId,
                        model = entry.model,
                        askAnswer = entry.askAnswer,
                        mode = entry.mode,
                        thinking = entry.thinking,
                        reasoningLevel = entry.reasoningLevel,
                        replyTo = entry.replyTo,
                    ),
                )
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                // still unreachable: the bubble offers «Retry», which reloads and settles again
                dropConnection()
                _state.update { ConversationReducer.connectionLost(it, describe(e)) }
            }
        }
    }

    // ── offline (SPEC §16.9) ────────────────────────────────────────────────

    /**
     * The shared reachability changed (ChatHome feeds it). Offline: ask the
     * local brain whether it can answer. Online again: store the queued
     * offline turns on the server, then show the server's copy.
     */
    fun onConnectivity(online: Boolean) {
        val wasUp = networkUp
        networkUp = online
        if (online && !wasUp) resumeDetachedTurn()
        val o = offline
        if (o == null) {
            if (online && (_state.value.offlineCopy || _state.value.error != null)) reload()
            return
        }
        refreshLocalModel()
        viewModelScope.launch {
            if (!online) {
                val route = OfflineRouter.decide(false, runCatching { o.brain.availability() }.getOrNull())
                if (!o.reachability.online()) _state.update { it.copy(offlineRoute = route) }
            } else {
                _state.update { it.copy(offlineRoute = null) }
                syncPending()
            }
        }
    }

    private suspend fun fallBackToLocal(): Boolean {
        val o = offline ?: return false
        o.reachability.markServerFailure()
        val route = OfflineRouter.decide(false, runCatching { o.brain.availability() }.getOrNull())
        _state.update { it.copy(offlineRoute = route) }
        return route == ChatRoute.LOCAL
    }

    private fun isUnreachable(e: Throwable): Boolean = if (e is BrainApiException) e.isNetwork else true

    private fun sendLocal(text: String, hasFiles: Boolean): Boolean {
        val o = offline ?: return false
        if (hasFiles || text.isEmpty()) {
            _events.tryEmit(ConversationEvent.Notice(o.texts.noAttachments))
            return false
        }
        val turnId = newTurnUuid()
        _editing.value = null
        _replyTo.value = null            // SPEC §350: an offline / phone turn carries no quote
        _state.update { ConversationReducer.userTurn(it, turnId, text) }
        localJob = viewModelScope.launch { runLocal(turnId, text) }
        return true
    }

    /**
     * One turn on the phone: the brain cache first (a few snippets into the
     * prompt), then the borrowed model, streamed. The answer is cited ("from
     * the cache of …"), shown, and queued to be stored on the server later.
     */
    private suspend fun runLocal(turnId: String, question: String) {
        val o = offline ?: return
        val askedAt = o.now()
        val before = _state.value
        val history = before.messages
            .filter { it.turnId != turnId && !it.isError && !it.streaming && it.text.isNotBlank() }
            .map { LocalChatMessage(if (it.role == Role.USER) "user" else "assistant", it.text) }
        val snippets = try {
            o.brain.search(CacheSearchRequest(question, limit = CACHE_SNIPPETS, server = o.ownerServer, userId = o.ownerUserId))
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            emptyList()
        }
        val built = o.prompt.build(o.texts.system, o.texts.cacheHeader, history, question, snippets, o.texts.date)
        val out = StringBuilder()
        var failure: String? = null
        var modelName: String? = null
        try {
            o.brain.generate(built.request).collect { ev ->
                when (ev) {
                    is LocalGenEvent.Text -> {
                        out.append(ev.piece)
                        _state.update { ConversationReducer.onServer(it, ServerMessage.TextDelta(turnId, ev.piece)) }
                    }
                    is LocalGenEvent.Done -> modelName = localModelName ?: ev.done.backend
                    is LocalGenEvent.Failed -> failure = ev.error.message.ifBlank { ev.error.code }
                }
            }
        } catch (e: CancellationException) {
            failure = null  // stopped by the user: keep what was written
        }
        withContext(NonCancellable) {
            val text = out.toString().trim()
            if (failure != null || text.isEmpty()) {
                _state.update { ConversationReducer.fail(it, turnId, o.texts.failed) }
                return@withContext
            }
            val answer = o.citation(built.used)?.let { "$text\n\n*$it*" } ?: text
            val placeholder = before.conversation ?: HistoryConversation(
                id = PendingTurn.LOCAL_PREFIX + newTurnUuid(),
                title = question.take(60),
                projectId = before.newChatProjectId,
                channel = "app",
                category = "chat",
                agentId = before.newChatAgentId?.takeIf { it != ConversationState.AGENT_NONE },
                createdAt = askedAt,
                updatedAt = askedAt,
            )
            val model = o.modelLabel(modelName)
            _state.update { st ->
                st.copy(
                    conversation = st.conversation ?: placeholder,
                    newChatProjectId = null,
                    messages = st.messages.map { m ->
                        when {
                            m.turnId != turnId -> m
                            m.role == Role.ASSISTANT -> m.copy(text = answer, streaming = false, offline = true, model = model)
                            else -> m.copy(offline = true)
                        }
                    },
                    busy = false, turnId = null, status = null,
                )
            }
            val cid = _state.value.conversation?.id ?: placeholder.id
            o.queue.add(
                PendingTurn(
                    turnId = turnId, conversationId = cid,
                    projectId = placeholder.projectId.takeIf { cid == placeholder.id },
                    agentId = before.newChatAgentId.takeIf { cid == placeholder.id },
                    question = question, answer = answer, askedAt = askedAt, answeredAt = o.now(), model = model,
                ),
            )
        }
        if (o.reachability.online()) syncPending()
    }

    /** Stores the queued offline turns; the conversation on screen then shows the server's copy. */
    private suspend fun syncPending() {
        val o = offline ?: return
        val sync = pendingSync ?: return
        if (_state.value.busy) return    // the running turn is queued when it ends, then synced
        val report = if (o.queue.all().isEmpty()) null else sync.sync()
        val cur = _state.value.conversation
        val mapped = cur?.let { report?.created?.get(it.id) }
        when {
            mapped != null -> {
                _state.update { it.copy(conversation = it.conversation?.copy(id = mapped)) }
                reload()
            }
            cur != null && (cur.id in report?.touched.orEmpty() || _state.value.offlineCopy || _state.value.error != null) -> reload()
        }
        report?.touched?.forEach { id ->
            runCatching { source.conversation(id, limit = 1).conversation }.getOrNull()?.let { bus.updated(it) }
        }
    }

    /** Stops the answer being written (`cancel`); the server answers with a cancelled `done`. */
    fun stop() {
        if (_state.value.busy && localJob?.isActive == true) {
            localJob?.cancel()
            return
        }
        val turn = _state.value.turnId
        if (turn == null) {
            stopUntracked()
            return
        }
        val cid = _state.value.conversation?.id
        outboxRemove(turn)                                   // stopped on purpose: not re-sent
        viewModelScope.launch {
            val ok = runCatching {
                val c = connection
                if (c != null) {
                    c.send(ClientMessage.Cancel(turn))
                } else {
                    // detached (SPEC §16.8): the turn still runs on the server — take it over, then stop it
                    reattachJob?.cancel()
                    val conn = connected()
                    if (cid != null) conn.send(ClientMessage.Attach(cid))
                    conn.send(ClientMessage.Cancel(turn))
                }
            }.isSuccess
            if (!ok) _state.update { ConversationReducer.fail(it, turn, texts.connectionLost) }
        }
    }

    /**
     * «Stop» with no WebSocket turn of ours: a regenerate (REST) or a bubble
     * left drawn as running. A turn the server still runs is attached and
     * cancelled; either way the stored branch replaces what is on screen.
     */
    private fun stopUntracked() {
        val cid = _state.value.conversation?.id ?: return
        viewModelScope.launch {
            runCatching {
                val st = source.turnState(cid)
                val running = st.turnId
                if (st.streaming && running != null) {
                    reattachJob?.cancel()
                    val conn = connected()
                    conn.send(ClientMessage.Attach(cid))
                    conn.send(ClientMessage.Cancel(running))
                }
            }
            regenJob?.cancel()
            refreshAfterTurn(cid)
        }
    }

    // ── in-chat voice mode ──────────────────────────────────────────────────

    /** A paid model is selected and not confirmed yet for this chat: the voice mode waits for a typed turn. */
    fun needsPaidConfirmation(): Boolean = paidToConfirm() != null

    /**
     * The conversation a voice chat speaks into: the open one, or a new chat
     * created now (with its project, agent and folders) so the first spoken
     * turn already lands in it.
     */
    suspend fun voiceChatConversation(): String = ensureConversation()

    /** Read at every spoken turn: this chat, and the model of the «Reason» toggle / selector right now. */
    fun voiceTurnOptions(): TurnOptions {
        val tm = turnModel()
        return TurnOptions(
            conversationId = _state.value.conversation?.id?.takeUnless { it.startsWith(PendingTurn.LOCAL_PREFIX) },
            model = tm.model,
            thinking = tm.thinking,
            reasoningLevel = tm.reasoningLevel,
        )
    }

    /** The voice chat's turns as normal messages of this conversation ([io.github.enricof64.eri.chat.voice.VoiceChatBridge]). */
    val voiceSink: VoiceChatSink = object : VoiceChatSink {
        override fun heard(turnId: String, text: String) {
            _editing.value = null
            _state.update { ConversationReducer.userTurn(it, turnId, text) }
        }

        override fun answer(turnId: String, text: String) {
            _state.update { ConversationReducer.voiceAnswer(it, turnId, text) }
        }

        override fun finished(turnId: String) {
            _state.update { st -> st.copy(messages = st.messages.map { if (it.turnId == turnId) it.copy(streaming = false) else it }) }
            val cid = _state.value.conversation?.id ?: return
            viewModelScope.launch {
                // another spoken turn already started: its end refreshes (a reload now would drop its bubbles)
                val live = _state.value.turnId
                if (live != null && live != turnId) return@launch
                refreshAfterTurn(cid)
            }
        }
    }

    /** An approval asked during a spoken turn (SPEC §26.3): shown as a card in this chat. */
    fun voiceApproval(card: io.github.enricof64.eri.shared.model.ApprovalCard) {
        val cid = _state.value.conversation?.id
        _approvals.update { InlineApprovalsUi.received(it, card, card.conversationId ?: cid, cid) }
    }

    // ── turns that outlive the socket (SPEC §16.8) ──────────────────────────

    /**
     * The app is in the foreground again: a turn whose socket died meanwhile is
     * re-attached (or, if it finished, the conversation is reloaded); a turn
     * started elsewhere and still running is picked up too.
     */
    fun onForeground() {
        inForeground = true
        // SPEC §197: a key added while the app was away brings its models; also refreshes the phone's own
        loadModels()
        ChatFocus.focus.setForeground(true)
        startDeferredTimers()
        val s = _state.value
        val cid = s.conversation?.id ?: return
        sendView(cid, visible = true)
        if (!s.loading && !s.offlineCopy) watchLive(cid)
        // no socket: nothing replays the cards asked meanwhile (SPEC §47.2)
        if (connection == null && !s.loading && !s.offlineCopy) viewModelScope.launch { refreshPendingApprovals(cid) }
        when {
            resumeDetachedTurn() -> Unit
            // the socket looks open but may have died silently while away: ask the server
            s.busy && s.turnId != null && connection != null -> viewModelScope.launch { s.turnId?.let { t -> checkFinishedTurn(cid, t) } }
            staleTurn(s) -> viewModelScope.launch { checkRunningTurn(cid) }
            !s.busy && !s.loading && !s.offlineCopy -> viewModelScope.launch { checkRunningTurn(cid) }
        }
    }

    // ── a chat on screen stays live (SPEC §153.1) ───────────────────────────

    /** The «since seq» check of the chat on screen; re-armed while background work is pending. */
    private var liveJob: Job? = null

    /** The last turn this screen saw end: `GET …/turn` may still call it streaming for a moment. */
    private var endedTurnId: String? = null

    /**
     * Checks `GET …/turn` for the chat on screen — and keeps checking while
     * background work is still to come there. Only then is the socket opened
     * (opening a chat opens none): the server pushes `conversation_updated` and
     * streams the turn it starts here when the job is done.
     */
    private fun watchLive(cid: String) {
        if (!inForeground) return
        scheduleLiveCheck(cid, 0)
    }

    private fun scheduleLiveCheck(cid: String, delayMs: Long) {
        liveJob?.cancel()
        liveJob = viewModelScope.launch {
            if (delayMs > 0) delay(delayMs)
            liveCheck(cid)
        }
    }

    private suspend fun liveCheck(cid: String) {
        val st = try {
            source.turnState(cid)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            null
        }
        val s = _state.value
        if (s.conversation?.id != cid || s.offlineCopy) return
        if (st != null) {
            val newer = st.lastSeq > ConversationReducer.shownSeq(s)
            when {
                // a turn the server started here (a job's continuation): show it live
                st.streaming && !s.busy && st.turnId != endedTurnId -> {
                    if (st.serverTurn) reloadKeepingLive(cid)
                    _state.update { ConversationReducer.attached(it, st, stillReconnecting = true) }
                    scheduleReattach()
                }
                // the entry that turn answers arrived while it already streams here
                s.busy && TurnStatus.isServerTurn(s.turnId) && newer -> reloadKeepingLive(cid)
                !st.streaming && !s.busy && newer -> refreshAfterTurn(cid)
            }
            if (st.bgPending > 0 && connection == null && inForeground && networkUp) {
                try {
                    connected().send(ClientMessage.View(cid, visible = true))
                } catch (e: CancellationException) {
                    throw e
                } catch (_: Exception) {
                    // no socket: the poll still finds what changed
                }
            }
        }
        // again only while work is still to come here, or a turn streams that no socket of ours follows
        val again = st != null && (st.bgPending > 0 || (st.streaming && connection == null))
        if (again && inForeground) scheduleLiveCheck(cid, LIVE_POLL_MS)
    }

    private suspend fun reloadKeepingLive(cid: String) {
        val keep = maxOf(HistorySource.PAGE_SIZE, _state.value.messages.size + 2).coerceAtMost(200)
        val page = runCatching { source.conversation(cid, limit = keep) }.getOrNull() ?: return
        if (_state.value.conversation?.id == cid) _state.update { ConversationReducer.loadedKeepingLive(it, page) }
    }

    /** The app left the screen: a socket that closes from now on waits for [onForeground]. */
    fun onBackground() {
        inForeground = false
        ChatFocus.focus.setForeground(false)
        // the server pushes the approvals shown here instead (SPEC §26.3)
        sendView(_state.value.conversation?.id, visible = false)
    }

    // ── the phone's Clock timer (SPEC §33) ──────────────────────────────────

    /** On screen for real: this chat AND the process (Android blocks background activity starts). */
    private fun foregroundNow(): Boolean = inForeground && (clockHost?.appInForeground() ?: true)

    /**
     * The server's `set_timer`. HONEST answer: `ok` only when the Clock intent
     * was started in the foreground; in the background the timer is deferred
     * (`deferred`, not set: the server keeps its end push until the app
     * confirms a later start) or simply not set.
     */
    private suspend fun setTimerAction(
        id: String, raw: kotlinx.serialization.json.JsonObject, seconds: Int, label: String?,
        call: suspend (Int, String?) -> String?,
    ): ClientMessage.ActionResult {
        val host = clockHost
        val decision = ClockTimerPolicy.onAction(foregroundNow(), PhoneTimer.ref(raw), label,
            host?.nowMs() ?: 0L, _state.value.conversation?.id, canDefer = host != null)
        return when (decision) {
            ClockTimerPolicy.OnAction.StartNow -> {
                val error = startClock(call, seconds, label)
                ClientMessage.ActionResult(id, ok = error == null, error = error)
            }
            is ClockTimerPolicy.OnAction.Defer -> {
                host!!.store.save(host.store.load().filter { it.timerId != decision.pending.timerId } + decision.pending)
                runCatching { host.showReady(decision.pending) }
                ClientMessage.ActionResult(id, ok = false, error = ClockTimerPolicy.DEFERRED,
                    result = kotlinx.serialization.json.buildJsonObject {
                        put("deferred", kotlinx.serialization.json.JsonPrimitive(true))
                    })
            }
            is ClockTimerPolicy.OnAction.NotSet -> ClientMessage.ActionResult(id, ok = false, error = decision.reason)
        }
    }

    private suspend fun startClock(call: suspend (Int, String?) -> String?, seconds: Int, label: String?): String? = try {
        call(seconds, label)
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        e.message ?: "failed"
    }

    private var startingDeferred = false

    /**
     * Back on screen (or the «tap to start» notification): the deferred Clock
     * timers start for the time LEFT — after the server said yes (`set`), never
     * before, so a timer gets the Clock or the server's push, not both.
     */
    private fun startDeferredTimers() {
        val host = clockHost ?: return
        val call = phoneTimer ?: return
        if (startingDeferred || host.store.load().isEmpty()) return
        startingDeferred = true
        viewModelScope.launch {
            try {
                for (p in host.store.load()) {
                    if (!foregroundNow()) break                     // gone again: next time
                    if (!ClockTimerPolicy.worthStarting(p, host.nowMs())) { dropDeferred(host, p); continue }
                    val confirmed = try {
                        source.timerPhone(p.timerId, "set")
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: BrainApiException) {
                        if (!e.isNetwork) dropDeferred(host, p)    // too late / gone: the push stays
                        continue
                    } catch (e: Exception) {
                        continue                                    // unreachable: retried next time
                    }
                    dropDeferred(host, p)
                    val left = ClockTimerPolicy.secondsLeft(confirmed)
                    val error = if (left == null) "too late" else startClock(call, left, p.label)
                    val card = if (error == null) confirmed else reportClockFailed(p.timerId)
                    card?.let { t -> _state.update { ConversationReducer.timerChanged(it, t) } }
                }
            } finally {
                startingDeferred = false
            }
        }
    }

    private fun dropDeferred(host: ClockTimerHost, p: PendingClockTimer) {
        host.store.save(host.store.load().filter { it.timerId != p.timerId })
        runCatching { host.cancelReady(p.timerId) }
    }

    /** The server accepted the start but the Clock refused: give the end push back to it. */
    private suspend fun reportClockFailed(timerId: String): io.github.enricof64.eri.shared.history.ChatTimer? {
        repeat(3) { attempt ->
            try {
                return source.timerPhone(timerId, "failed")
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                if (!e.isNetwork) return null
            } catch (_: Exception) {
            }
            delay(1000L * (attempt + 1))
        }
        return null
    }

    // ── approvals in the conversation (SPEC §26.3) ──────────────────────────

    /**
     * The pending cards of [cid] over REST (SPEC §47.2). The socket replays them
     * on `attach`/`view`, but a chat opened from a notification («Apri») or
     * after a turn that ended in the background has no socket, so a request
     * asked meanwhile was only on the phone's notification (2026-10-14).
     * Merged by id with what the socket brings; a failure changes nothing.
     */
    private suspend fun refreshPendingApprovals(cid: String) {
        val cards = try {
            source.pendingApprovals(cid)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            return
        }
        if (_state.value.conversation?.id != cid) return
        for (card in cards) {
            _approvals.update { InlineApprovalsUi.received(it, card, card.conversationId ?: cid, cid) }
        }
    }

    /**
     * Tells the server what is on screen. Only on an open socket: without one
     * the server already counts this client as gone.
     */
    private fun sendView(conversationId: String?, visible: Boolean) {
        val c = connection ?: return
        viewModelScope.launch { runCatching { c.send(ClientMessage.View(conversationId, visible)) } }
    }

    /**
     * «Annulla» on a timer card (SPEC §33). For a timer of the phone's Clock app
     * only the card closes: the screen tells to stop it in the Clock app.
     */
    fun cancelTimer(timer: io.github.enricof64.eri.shared.history.ChatTimer) {
        viewModelScope.launch {
            try {
                val t = source.timerAction(timer.id, "cancel")
                _state.update { ConversationReducer.timerChanged(it, t) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _events.tryEmit(ConversationEvent.Notice(describe(e)))
            }
        }
    }

    /**
     * «Condensa ora» in the ring's popover (SPEC §34.2): the older turns become
     * the summary now; the ring and the divider follow the answer. Errors
     * (nothing to condense, a turn running, failed) are a short message.
     */
    fun condenseNow() {
        val s = _state.value
        val cid = s.conversation?.id ?: return
        if (s.condensing || s.offlineCopy) return
        _state.update { it.copy(condensing = true) }
        viewModelScope.launch {
            try {
                val r = source.condense(cid)
                _state.update { if (it.conversation?.id == cid) ConversationReducer.condensedNow(it, r) else it.copy(condensing = false) }
            } catch (e: CancellationException) {
                _state.update { it.copy(condensing = false) }
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(condensing = false) }
                _events.tryEmit(ConversationEvent.Notice(describe(e)))
            }
        }
    }

    /** The picture of an approval card, or null (none, offline, another person's). */
    suspend fun approvalImage(id: String): ByteArray? {
        val load = approvalImageSource ?: return null
        return try { load(id) } catch (e: CancellationException) { throw e } catch (_: Exception) { null }
    }

    /**
     * «Approva» (after the unlock, done by the screen) or «Nega» on a card.
     * `remember` (SPEC §157.3): «Consenti … per questa sessione», only when the card offers it.
     */
    fun decideApproval(id: String, approve: Boolean, remember: Boolean = false) {
        val call = decideApproval ?: return
        val card = _approvals.value.cards.firstOrNull { it.id == id } ?: return
        val nonce = card.nonce ?: return
        if (id in _approvals.value.sending) return
        _approvals.update { InlineApprovalsUi.sending(it, id) }
        viewModelScope.launch {
            try {
                val r = call(id, if (approve) ApprovalDecision.APPROVE else ApprovalDecision.DENY, nonce,
                    approve && remember && card.canRemember)
                _approvals.update { InlineApprovalsUi.confirmed(InlineApprovalsUi.decided(it, id, approve), id, r.status) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                _approvals.update { InlineApprovalsUi.failed(it, id, ApprovalLogic.errorLabel(e.status, e.code)) }
            } catch (_: Exception) {
                _approvals.update { InlineApprovalsUi.failed(it, id, ApprovalLogic.errorLabel(0, null)) }
            }
        }
    }

    private val batchRunner by lazy {
        decideBatch?.let { call ->
            io.github.enricof64.eri.chatui.approval.ApprovalBatchRunner(
                get = { _approvals.value }, set = { f -> _approvals.update(f) }, call = call)
        }
    }

    /** SPEC §312: tick or untick one member of a group card. */
    fun toggleGroupItem(groupId: String, id: String) = _approvals.update { InlineApprovalsUi.toggle(it, groupId, id) }

    fun selectAllGroup(groupId: String, all: Boolean) = _approvals.update { InlineApprovalsUi.selectAll(it, groupId, all) }

    fun dismissGroup(groupId: String) = _approvals.update { InlineApprovalsUi.dismissGroup(it, groupId) }

    /**
     * SPEC §312.2: «Approve selected (N)» (after the confirmation and ONE unlock, done by the screen), «Deny all» or the
     * «Deny» of one row ([only]); `batch_id` is kept across retries by the runner.
     */
    fun decideGroup(group: io.github.enricof64.eri.shared.model.ApprovalGroup, approve: Boolean, only: String? = null, ids: Set<String>? = null) {
        val runner = batchRunner ?: return
        viewModelScope.launch {
            runner.decide(group, if (approve) ApprovalDecision.APPROVE else ApprovalDecision.DENY, only, ids)
        }
    }

    /**
     * «Retry» on an answer whose connection was lost: reconnect and re-attach to
     * the turn, or show it from the archive if it finished meanwhile.
     */
    fun retryConnection() {
        val s = _state.value
        if (s.lostTurnId == null || s.conversation == null) return
        interruptedEntry?.takeIf { it.turnId == s.lostTurnId }?.let { entry ->
            interruptedEntry = null
            resend(entry)
            return
        }
        _state.update { ConversationReducer.retrying(it) }
        scheduleReattach()
    }

    /**
     * Picks up a turn left without its socket (app back on screen, network
     * back): re-attaches to it, or retries one whose connection was lost.
     * Returns false when there is none.
     */
    private fun resumeDetachedTurn(): Boolean {
        val s = _state.value
        if (s.conversation == null || !canReconnectNow) return false
        return when {
            s.lostTurnId != null -> { retryConnection(); true }
            s.reattaching || (s.busy && s.turnId != null && connection == null) -> {
                _state.update { ConversationReducer.detached(it) }
                if (reattachJob?.isActive != true) scheduleReattach()
                true
            }
            else -> false
        }
    }

    /** After loading [cid]: if a turn of it is still running on the server, show it and re-attach. */
    private suspend fun checkRunningTurn(cid: String) {
        val st = try {
            source.turnState(cid)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            return
        }
        val s = _state.value
        if (s.conversation?.id != cid) return
        if (st.streaming) {
            if (s.busy && s.turnId != null && connection != null) return            // already streaming it here
            _state.update { ConversationReducer.attached(it, st, stillReconnecting = true) }
            scheduleReattach()
        } else if (s.reattaching || s.lostTurnId != null || staleTurn(s)) {
            // it finished while we were away: show the stored answer (steps included)
            // or a bubble left drawn as running: show the stored answer
            refreshAfterTurn(cid)
        }
    }

    /** The turn [turnId] is on screen as running: if the server says it ended, show the stored answer. */
    private suspend fun checkFinishedTurn(cid: String, turnId: String) {
        val st = runCatching { source.turnState(cid) }.getOrNull() ?: return
        val s = _state.value
        if (s.conversation?.id != cid || s.turnId != turnId) return
        if (!st.streaming && st.turnId == turnId) refreshAfterTurn(cid)
    }

    /**
     * Reconnects and sends `attach`, a few times with back-off. When the socket
     * cannot be opened, `GET …/turn` says whether the turn already ended (then
     * the stored answer is shown). Only after [REATTACH_TRIES] failures on
     * screen and online is the turn marked as lost (with «Retry»); in the
     * background or offline it just waits for [onForeground] / [onConnectivity].
     */
    private fun scheduleReattach() {
        val cid = _state.value.conversation?.id ?: return
        reattachJob?.cancel()
        // a restart takes 15-20 s: more tries, a jittered exponential pause capped at 30 s (SPEC §217)
        val tries = if (restartNoticed) RESTART_REATTACH_TRIES else REATTACH_TRIES
        reattachJob = viewModelScope.launch {
            repeat(tries) { attempt ->
                if (attempt > 0) delay(if (restartNoticed) restartBackoff.next() else REATTACH_BACKOFF_MS * (1L shl (attempt - 1)))
                val s = _state.value
                if (!s.reattaching || s.conversation?.id != cid) return@launch
                if (!canReconnectNow) return@launch          // resumed by onForeground / onConnectivity
                val ok = try {
                    val conn = connected()
                    resendPendingResults(conn)
                    conn.send(ClientMessage.Attach(cid))
                    restartNoticed = false
                    restartBackoff.reset()
                    true
                } catch (e: CancellationException) {
                    throw e
                } catch (_: Exception) {
                    dropConnection()
                    false
                }
                if (ok) return@launch
                // no socket: the REST view of the turn may still tell that it is over
                val st = try {
                    source.turnState(cid)
                } catch (e: CancellationException) {
                    throw e
                } catch (_: Exception) {
                    null
                }
                if (st != null && !st.streaming) {
                    if (!offerRetryOfInterrupted(st)) refreshAfterTurn(cid)
                    return@launch
                }
            }
            if (!canReconnectNow) return@launch
            _state.update { s -> if (s.reattaching && s.conversation?.id == cid) ConversationReducer.connectionLost(s, texts.reconnectFailed) else s }
        }
    }

    /** Answers a `device_action`: kept until the turn ends, so a socket that died with it does not lose it. */
    private suspend fun answerAction(conn: AssistTransport, result: ClientMessage.ActionResult) {
        pendingResults.remember(result)
        // the phone's read can outlive its socket (a location fix, a permission dialog): the answer goes to the
        // connection that is current NOW; with none, resendPendingResults sends it on the next one
        val target = if (connection === conn) conn else connection ?: return
        if (target !== conn) resentResults = true       // a server with no turn for it answers action.unexpected
        try {
            target.send(result)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // the socket is gone too: resendPendingResults sends it on the next one
        }
    }

    /**
     * After a reconnect, hello first, then the phone's unconfirmed answers (same action `id`s),
     * then `attach`: with the server's suspended turns on (§219) the result resumes the turn on this
     * socket and `attach` finds it running; an answer the server already handled is ignored there
     * (B9). Order matters: after `attach` the app would settle the turn as ended before the
     * resumed stream arrives.
     */
    private suspend fun resendPendingResults(conn: AssistTransport) {
        for (r in pendingResults.all()) {
            conn.send(r)
            resentResults = true
        }
    }

    private suspend fun ensureConversation(): String {
        _state.value.conversation?.takeIf { it.id.startsWith(PendingTurn.LOCAL_PREFIX) }?.let { local ->
            val created = pendingSync?.sync()?.created?.get(local.id)
                ?: throw BrainApiException(0, "network", "offline chat not synced yet")
            val conv = source.conversation(created, limit = 1).conversation
            _state.update { it.copy(conversation = conv) }
            bus.updated(conv)
            return conv.id
        }
        _state.value.conversation?.let { return it.id }
        val created = source.createConversation(
            // AGENT_NONE goes as is: "the plain assistant, not the project's default"
            ConversationCreate(projectId = _state.value.newChatProjectId, agentId = _state.value.newChatAgentId,
                knowledgeFolders = _state.value.newChatFolders.takeIf { it.isNotEmpty() }),
        )
        _state.update { it.copy(conversation = created, newChatProjectId = null, newChatFolders = emptyList()) }
        // the toggle chosen before the first message belongs to the new chat
        reasoningStore.set(created.id, _reasoning.value)
        paidConfirmed = ChatModels.adopt(paidConfirmed, created.id)
        bus.updated(created)
        return created.id
    }

    // ── regenerate, branches, promote ───────────────────────────────────────

    /** A new answer to the last question of the active branch, as a sibling of [assistant]. */
    fun regenerate(assistant: UiMessage) {
        val s = _state.value
        val cid = s.conversation?.id ?: return
        if (s.busy || !s.canSend || assistant.role != Role.ASSISTANT) return
        paidToConfirm()?.let { paid ->
            _modelChoice.update { it.copy(confirm = PaidConfirm(paid, regenerate = assistant)) }
            return
        }
        _state.update { ConversationReducer.regenerating(it, assistant.id) }
        val tm = turnModel()
        regenJob = viewModelScope.launch {
            try {
                source.regenerate(cid, tm.model, tm.thinking, tm.reasoningLevel)
                refreshAfterTurn(cid)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { ConversationReducer.fail(it, null, say(e, io.github.enricof64.eri.shared.net.ChatErrorWhat.REGENERATE)) }
                refreshAfterTurn(cid)
                checkRunningTurn(cid)
                _events.tryEmit(ConversationEvent.Notice(say(e, io.github.enricof64.eri.shared.net.ChatErrorWhat.REGENERATE)))
            }
        }
    }

    /** A bubble drawn as running that no live job of this screen is writing (SPEC §16.8). */
    private fun staleTurn(s: ConversationState): Boolean =
        ConversationReducer.stale(s) && regenJob?.isActive != true && localJob?.isActive != true

    /** Shows the alternative [toId] of a message ("‹ 2/3 ›"): its branch becomes the active one. */
    fun switchBranch(toId: String) {
        val s = _state.value
        val cid = s.conversation?.id ?: return
        if (s.busy || s.offlineCopy) return
        _state.update { it.copy(busy = true) }
        viewModelScope.launch {
            try {
                val page = source.switchBranch(cid, toId)
                _state.update { ConversationReducer.loaded(it, page).copy(busy = false) }
                runCatching { cache.savePage(page) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(busy = false) }
                _events.tryEmit(ConversationEvent.Notice(describe(e)))
            }
        }
    }

    /**
     * Moves turns of an assistant/API conversation into a new chat (SPEC §16.5):
     * from [fromMessageId] (null = the server's default, the last turn) to the end.
     */
    fun promote(fromMessageId: String?, throughMessageId: String? = null) {
        val cid = _state.value.conversation?.id ?: return
        viewModelScope.launch {
            try {
                val res = source.promote(cid, PromoteRequest(fromMessageId, throughMessageId))
                val created = res.conversation ?: return@launch
                bus.updated(created)
                open(created.id)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _events.tryEmit(ConversationEvent.Notice(describe(e)))
            }
        }
    }

    // ── «Non va» (SPEC §152) ────────────────────────────────────────────────

    /** The report on answer [messageId] (null = none yet), or the error text. */
    fun loadFeedback(messageId: String, onResult: (io.github.enricof64.eri.shared.history.ChatFeedback?, String?) -> Unit) {
        val cid = _state.value.conversation?.id ?: return
        viewModelScope.launch {
            try {
                onResult(source.feedback(cid, messageId), null)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                onResult(null, describe(e))
            }
        }
    }

    /** «Non va» with an optional one-line note: the server diagnoses the turn in the background. */
    fun sendFeedback(messageId: String, note: String, onResult: (io.github.enricof64.eri.shared.history.ChatFeedback?, String?) -> Unit) {
        val cid = _state.value.conversation?.id ?: return
        viewModelScope.launch {
            try {
                onResult(source.sendFeedback(cid, messageId, io.github.enricof64.eri.shared.history.ChatFeedbacks.note(note)), null)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                onResult(null, describe(e))
            }
        }
    }

    // ── conversation actions (top bar) ──────────────────────────────────────

    fun rename(title: String) {
        val t = title.trim()
        if (t.isNotEmpty()) patch(ConversationPatch(title = t))
    }

    fun setPinned(pinned: Boolean) { patch(ConversationPatch(pinned = pinned)) }

    fun setArchived(archived: Boolean) { patch(ConversationPatch(archived = archived)) }

    fun moveToProject(projectId: String?) {
        patch(ConversationPatch(project = projectId?.let { ProjectTarget.Into(it) } ?: ProjectTarget.None))
    }

    private fun patch(p: ConversationPatch) {
        val cid = _state.value.conversation?.id ?: return
        viewModelScope.launch {
            try {
                val updated = source.patchConversation(cid, p)
                _state.update { it.copy(conversation = updated) }
                bus.updated(updated)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _events.tryEmit(ConversationEvent.Notice(describe(e)))
            }
        }
    }

    fun delete() {
        val cid = _state.value.conversation?.id ?: return
        viewModelScope.launch {
            try {
                source.deleteConversation(cid)
                runCatching { cache.remove(cid) }
                bus.deleted(cid)
                newChat()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _events.tryEmit(ConversationEvent.Notice(describe(e)))
            }
        }
    }

    /** The active branch as Markdown, to the share sheet. */
    fun export() {
        val c = _state.value.conversation ?: return
        viewModelScope.launch {
            try {
                _events.tryEmit(ConversationEvent.Share(c.title, source.exportMarkdown(c.id)))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _events.tryEmit(ConversationEvent.Notice(describe(e)))
            }
        }
    }

    // ── socket ──────────────────────────────────────────────────────────────

    private suspend fun connected(): AssistTransport = connectLock.withLock {
        connection?.let { return it }
        // client = "chat" on EVERY connection: otherwise the server files the
        // turns under the daily "assistant" conversation (SPEC §16.5).
        val base = hello(sessionId)
        // resuming a turn the server may hold (§219): the hello names the conversation, which already exists
        // there (never a local, not yet synced one), so the answer to the server's call is matched to it
        val resumeCid = _state.value.conversation?.id
            ?.takeIf { (restartNoticed || !pendingResults.isEmpty) && !it.startsWith(PendingTurn.LOCAL_PREFIX) }
        val conn = connect(base.copy(client = CHAT_CLIENT, conversationId = base.conversationId ?: resumeCid,
            deviceTools = listOfNotNull(if (phoneTimer != null) PhoneTimer.SPEC else null, phoneLocation?.spec())))
        connection = conn
        reader = viewModelScope.launch {
            try {
                conn.incoming.collect { frame ->
                    if (frame !is AssistFrame.Message) return@collect // tts=false: no audio
                    onServer(conn, frame.message)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // closed or broken socket: handled below like a normal close
            } finally {
                if (connection === conn) connection = null
                // The server keeps answering a chat turn without us (SPEC §16.8):
                // not an error — reconnect and re-attach to it.
                val s = _state.value
                if (s.busy && s.turnId != null && s.conversation != null) {
                    _state.update { ConversationReducer.detached(it) }
                    if (reattachJob?.isActive != true && canReconnectNow) scheduleReattach()
                } else {
                    _state.update { ConversationReducer.disconnected(it, texts.connectionLost) }
                }
            }
        }
        conn
    }

    private suspend fun onServer(conn: AssistTransport, raw: ServerMessage) {
        // a known error code in the user's language (e.g. the provider's budget is used up)
        val m = if (raw is ServerMessage.Error) texts.errorText(raw.code)?.let { raw.copy(message = it) } ?: raw else raw
        if (m is ServerMessage.TurnState) {
            onTurnState(m.toStatus())
            return
        }
        if (m is ServerMessage.Error) {
            // SPEC §217: the server restarts. Not a failure: the turn stays on screen as «reconnecting»,
            // its text stays in the outbox, and the close that follows reattaches with a longer back-off.
            if (WsProtocol.isRestart(m.code)) {
                restartNoticed = true
                _state.update { ConversationReducer.detached(it) }
                return
            }
            // the answer to the results we just sent again, from a server with no turn for them
            // (the flag of §219 is off, or it restarted without a row): the turn's fate comes from `attach`
            if (m.code == WsProtocol.ERROR_ACTION_UNEXPECTED && resentResults) {
                resentResults = false
                pendingResults.clear()
                return
            }
        }
        when (m) {
            is ServerMessage.Ready -> sessionId = m.sessionId
            // Only `set_timer` (SPEC §33) and `current_location` (SPEC §40) are
            // declared; anything else is answered anyway so the turn never hangs.
            is ServerMessage.DeviceActionRequest -> {
                val loc = phoneLocation
                if (loc != null && m.name == loc.name) {
                    // off the socket reader: the read can take ~5 s (or a permission dialog)
                    viewModelScope.launch {
                        val res = locationResult(loc, m.id, m.args)
                        answerAction(conn, res)              // socket gone: sent again after the reconnect
                    }
                } else {
                    val call = phoneTimer
                    val args = if (m.name == PhoneTimer.NAME) PhoneTimer.parse(m.args) else null
                    val result = when {
                        call == null || m.name != PhoneTimer.NAME ->
                            ClientMessage.ActionResult(m.id, ok = false, error = texts.unsupportedDeviceAction)
                        args == null -> ClientMessage.ActionResult(m.id, ok = false, error = "invalid arguments")
                        else -> setTimerAction(m.id, m.args, args.first, args.second, call)
                    }
                    answerAction(conn, result)
                }
            }
            is ServerMessage.ArtifactStored -> {
                val cid = m.artifact.conversationId ?: _state.value.conversation?.id
                _events.tryEmit(ConversationEvent.ArtifactStored(m.artifact.copy(conversationId = cid)))
            }
            is ServerMessage.ApprovalRequested -> {
                _approvals.update { InlineApprovalsUi.received(it, m.approval, m.conversationId, _state.value.conversation?.id) }
                return
            }
            is ServerMessage.ApprovalUpdated -> {
                _approvals.update { InlineApprovalsUi.received(it, m.approval, m.conversationId, _state.value.conversation?.id) }
                return
            }
            // SPEC §153.1: the chat on screen changed outside our stream: check what is new
            is ServerMessage.ConversationUpdated -> {
                if (m.conversationId == _state.value.conversation?.id) scheduleLiveCheck(m.conversationId, 0)
                return
            }
            else -> Unit
        }
        val before = _state.value
        _state.update { ConversationReducer.onServer(it, m) }
        // the turn is over for the server: its results will never be asked for again
        if (m is ServerMessage.Done || m is ServerMessage.Error) { pendingResults.clear(); resentResults = false }
        if (m is ServerMessage.Done) outboxRemove(m.turnId)
        if (m is ServerMessage.Error && before.busy && (m.turnId == null || m.turnId == before.turnId)) {
            // the server refused or failed the turn: it stores nothing, the text goes back
            val turn = before.turnId
            val pending = turn?.let { t -> outboxStore.load().firstOrNull { it.turnId == t } }
            outboxRemove(turn)
            if (pending != null) handBack(pending.text)
            // SPEC §350.2: the quoted message is gone for the server (404): said once, the text is back in the composer
            if (m.code == ERROR_REPLY_NOT_FOUND) {
                _replyTo.value = null
                _events.tryEmit(ConversationEvent.Notice(texts.replyNotFound.ifBlank { m.message }))
            }
        }
        if (m is ServerMessage.Done && m.turnId == before.turnId) {
            val cid = m.conversationId ?: _state.value.conversation?.id ?: return
            if (m.timings?.paid != null) refreshPaidTotal(cid)
            refreshAfterTurn(cid)
            // SPEC §153.1: the turn may have started background work: keep watching for its result
            endedTurnId = m.turnId
            if (!m.cancelled) scheduleLiveCheck(cid, 0)
        }
    }

    /** SPEC §40: the phone's position for the server; never kept, never shown in the chat. */
    private suspend fun locationResult(tool: DeviceTool, id: String, args: JsonObject): ClientMessage.ActionResult {
        val r = try {
            tool.execute(args)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            DeviceToolResult.fail(e.message ?: "errore")
        }
        return ClientMessage.ActionResult(id, ok = r.ok, result = r.result, error = r.error)
    }

    /** Answer to `attach`: still running → keep streaming it; finished → the stored answer. */
    private suspend fun onTurnState(st: TurnStatus) {
        val cid = st.conversationId ?: _state.value.conversation?.id ?: return
        if (_state.value.conversation?.id != cid) return
        if (st.streaming) {
            _state.update { ConversationReducer.attached(it, st) }
        } else if (!offerRetryOfInterrupted(st)) {
            _state.update { it.copy(reattaching = false) }
            refreshAfterTurn(cid)
        }
    }

    /**
     * SPEC §217: `turn_state` says a restart cut the turn this app sent (`error: interrupted`, with its
     * `turn_id`). The server stored the message and a «restarted» note, so the reload would call the message
     * delivered and drop it from the outbox; instead the bubble shows the cut with «Retry», which sends the same
     * turn id and text again ([retryConnection]). Returns false when it is not that case.
     */
    private suspend fun offerRetryOfInterrupted(st: TurnStatus): Boolean {
        if (st.error != WsProtocol.ERROR_INTERRUPTED) return false
        val turn = st.turnId ?: return false
        val entry = outboxStore.load().firstOrNull { it.turnId == turn } ?: return false
        val s = _state.value
        if (s.turnId != turn || !s.busy) return false          // only the turn on screen as running
        // only when the server STORED the message (with its restart note): one it never got is sent again
        // by the outbox as before (§16.8.1), without asking
        val cid = s.conversation?.id ?: return false
        val page = try {
            source.conversation(cid, limit = HistorySource.PAGE_SIZE)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            return false
        }
        if (!Outbox.stored(entry, ConversationReducer.loaded(s, page).messages)) return false
        interruptedEntry = entry
        pendingResults.clear()
        _state.update { ConversationReducer.connectionLost(it.copy(reattaching = false), texts.interrupted) }
        return true
    }

    /** After a turn: the stored branch (real ids, siblings, title) replaces the local bubbles. */
    private suspend fun refreshAfterTurn(cid: String) {
        try {
            val keep = maxOf(HistorySource.PAGE_SIZE, _state.value.messages.size + 2)
            val page = source.conversation(cid, limit = keep.coerceAtMost(200))
            if (_state.value.conversation?.id == cid || _state.value.conversation == null) {
                _state.update { ConversationReducer.loaded(it, page).copy(busy = false, turnId = null, status = null, reattaching = false) }
                settleOutbox(cid)
            }
            bus.updated(page.conversation)
            runCatching { cache.savePage(page) }
            if (page.conversation.title.isBlank()) awaitTitle(cid)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            _state.update { ConversationReducer.fail(it, null, texts.connectionLost) }
        }
    }

    /** The server titles a new chat in the background after the first exchange: pick it up. */
    private fun awaitTitle(cid: String) {
        viewModelScope.launch {
            repeat(3) {
                delay(TITLE_POLL_MS)
                val c = runCatching { source.conversation(cid, limit = 1).conversation }.getOrNull() ?: return@launch
                if (c.title.isNotBlank()) {
                    if (_state.value.conversation?.id == cid) _state.update { it.copy(conversation = c) }
                    bus.updated(c)
                    return@launch
                }
            }
        }
    }

    private suspend fun dropConnection() {
        val c = connectLock.withLock { connection.also { connection = null } }
        reader?.cancel()
        runCatching { c?.close() }
    }

    override fun onCleared() {
        reattachJob?.cancel()
        val c = connection
        connection = null
        reader?.cancel()
        if (c != null) {
            // viewModelScope is already cancelled here: close on a short-lived scope.
            MainScope().launch { withContext(NonCancellable) { runCatching { c.close() } } }
        }
    }

    private fun Throwable.isNetwork() = this is BrainApiException && isNetwork

    companion object {
        /** SPEC §350.2: `reply_to` names a message the server does not find in this conversation. */
        const val ERROR_REPLY_NOT_FOUND = "history.reply_not_found"
        const val HIGHLIGHT_MS = 1500L
        private const val MAX_REVEAL_PAGES = 40
        private const val REVEAL_PAGE_TIMEOUT_MS = 15_000L

        /** `hello.client` of this app (SPEC §16.5): its turns are `chat` conversations. */
        const val CHAT_CLIENT = "chat"

        private const val TITLE_POLL_MS = 3_000L

        /** SPEC §156: the largest original PDF the app downloads to show it. */
        const val PDF_MAX_BYTES = 50 * 1024 * 1024

        /** Brain-cache snippets asked for an offline turn (the prompt budget trims them further). */
        private const val CACHE_SNIPPETS = 8

        /** SPEC §153.1: how often a chat with background work pending checks `GET …/turn`. */
        private const val LIVE_POLL_MS = 12_000L

        /** Re-attach attempts after the socket closed mid-turn: immediately, then 1 and 2 s. */
        const val REATTACH_TRIES = 3
        private const val REATTACH_BACKOFF_MS = 1_000L

        /** SPEC §217: the server announced a restart: about a minute and a half of jittered back-off (cap 30 s). */
        const val RESTART_REATTACH_TRIES = 8

    }
}

@OptIn(ExperimentalUuidApi::class)
private fun newTurnUuid(): String = Uuid.random().toString()

/** Access-ordered map with a cap (java's LinkedHashMap(accessOrder) is not in common Kotlin): a read or a write makes the key the newest. */
private class SnapshotLru(private val max: Int) {
    private val map = LinkedHashMap<String, ConversationState>()
    operator fun get(key: String): ConversationState? = map.remove(key)?.also { map[key] = it }
    operator fun set(key: String, value: ConversationState) {
        map.remove(key)
        map[key] = value
        while (map.size > max) map.remove(map.keys.first())
    }
}
