// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.conversation

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.AttachmentLoad
import io.github.enricof64.eri.chat.data.AttachmentRules
import io.github.enricof64.eri.chat.data.ChatCache
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.ConversationChange
import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chat.offline.LocalAvailability
import io.github.enricof64.eri.chat.offline.OfflineChat
import io.github.enricof64.eri.chat.offline.OfflineRouter
import io.github.enricof64.eri.chat.offline.PendingSync
import io.github.enricof64.eri.chat.offline.PendingTurn
import io.github.enricof64.eri.chat.voice.VoiceChatSink
import io.github.enricof64.eri.shared.assist.voice.TurnOptions
import io.github.enricof64.eri.shared.history.AgentTarget
import io.github.enricof64.eri.shared.history.HistoryAttachment
import io.github.enricof64.eri.shared.history.AskRequest
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.history.ConversationPatch
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.ProjectTarget
import io.github.enricof64.eri.shared.history.PromoteRequest
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.TurnShare
import io.github.enricof64.eri.shared.net.AssistTransport
import io.github.enricof64.eri.shared.net.Backoff
import io.github.enricof64.eri.shared.net.PendingActionResults
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.channels.BufferOverflow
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
import kotlinx.coroutines.withContext

/**
 * The open conversation: archive pages (§16.3), turns streamed over the Assist
 * WebSocket (§1.3) with `client: "chat"`, regenerate / edit / branches,
 * attachments (§13.1), and a read-only offline copy.
 *
 * One instance per profile; opening another conversation reuses the same
 * socket (every turn names its `conversation_id`).
 */
class ConversationViewModel(
    internal val source: HistorySource,
    internal val cache: ChatCache,
    internal val bus: ConversationBus,
    /** Opens the Assist WebSocket with this hello (the real one: `AssistSocket.connect`). */
    internal val connect: suspend (ClientMessage.Hello) -> AssistTransport,
    /** The app's hello; [CHAT_CLIENT] is enforced on top of it. */
    internal val hello: (sessionId: String?) -> ClientMessage.Hello,
    /** Reads the bytes of a chosen file, off the main thread. */
    internal val readAttachment: suspend (PendingAttachment) -> AttachmentBytes,
    /** Model asked for with the «Reason» toggle on, whoever answers (null = no toggle). */
    val reasoningModel: String?,
    internal val texts: Texts,
    internal val describe: (Throwable) -> String,
    /** Offline mode (SPEC §16.9): the phone's model lent by Second Brain, and the queue of offline turns. */
    internal val offline: OfflineChat? = null,
    /** The «Reason» toggle of each conversation, kept on the device. */
    internal val reasoningStore: ReasoningStore = MemoryReasoningStore(),
    /** The composer's model selector (P3); null = no selector. */
    internal val models: ChatModelSource? = null,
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
    internal val phoneTimer: (suspend (seconds: Int, label: String?) -> String?)? = null,
    /**
     * SPEC §33.4: a `set_timer` that arrives while the app is in the background
     * (Android would drop the Clock intent silently) is deferred here and
     * started when the user comes back. Null = not deferred, only reported as
     * not set (the server then notifies the end).
     */
    internal val clockHost: ClockTimerHost? = null,
    /** The device copy of the user's chat preferences (SPEC §37.3). */
    private val chatPrefsStore: ChatPrefsStore = MemoryChatPrefsStore(),
    /**
     * SPEC §40: the phone's position (`current_location`), declared in hello.
     * The server asks for it itself (weather, nearby_places, location) and
     * never shows it to the model. Null = not declared.
     */
    internal val phoneLocation: DeviceTool? = null,
    /**
     * SPEC §16.8.1: messages sent but not yet stored by the server, on the
     * device, re-sent when a reload shows the server never got them.
     */
    internal val outboxStore: OutboxStore = MemoryOutboxStore(),
    internal val nowMs: () -> Long = { kotlin.time.Clock.System.now().toEpochMilliseconds() },
    /** [describe] with the action that failed («Invio del messaggio: …»); null = [describe]. */
    private val describeWhat: ((Throwable, io.github.enricof64.eri.shared.net.ChatErrorWhat) -> String)? = null,
    /**
     * SPEC §392: the queue of messages written without a connection (iOS Chat). With it a message that can wait is kept on the
     * device, queued when the server cannot be reached and sent when it answers again, instead of being handed back to the composer
     * (the outbox is then not used). Null = as before (Android).
     */
    internal val offlineQueue: OfflineQueue? = null,
    /** The scope the view model runs in; null = the usual one (main dispatcher). A host that owns its scope passes it. */
    scope: kotlinx.coroutines.CoroutineScope? = null,
    /** What creates the chat of a first message (project, agent, folders, space...); null = a chat with the project, agent and folders of [ConversationState]. */
    internal val createRequest: ((ConversationState) -> ConversationCreate?)? = null,
    /** A host's own answer to a `device_action` (the iOS chat's tools); null = the timer and location tools above, else «unsupported». */
    internal val hostActions: (suspend (id: String, name: String, args: kotlinx.serialization.json.JsonObject) -> ClientMessage.ActionResult)? = null,
    /** Makes the id of a turn (a host that numbers them for its tests passes its own). */
    internal val newTurnId: () -> String = { newTurnUuid() },
    /** The files of a turn went out with its text: the host lets go of what it held for them (iOS: security-scoped URLs). */
    internal val releaseAttachments: ((List<PendingAttachment>) -> Unit)? = null,
    /** The model chosen for each conversation, remembered on the device (the iOS chat); null = not remembered. */
    internal val choiceStore: ModelChoiceStore? = null,
    /** SPEC §713: a TEMPORARY chat. Fixed at construction; every persistence is cut (see TemporaryMode.kt), ChatFocus is not touched. */
    internal val temporaryMode: Boolean = false,
) : ViewModel(scope ?: io.github.enricof64.eri.chat.defaultViewModelScope()) {

    internal fun say(e: Throwable, what: io.github.enricof64.eri.shared.net.ChatErrorWhat): String = describeWhat?.invoke(e, what) ?: describe(e)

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

    internal val _state = MutableStateFlow(ConversationState())

    /** SPEC §713.15: the message tree of a temporary chat (empty and unused in a stored chat). */
    internal val tempTree = TempTree()

    /** Groups the messages queued from the new chat on screen (their chat does not exist yet); renewed by [newChat]. */
    internal var draftKey: String = newTurnId()

    val state: StateFlow<ConversationState> = _state.asStateFlow()

    /** The conversation the person tapped last: any answer for another id is dropped. */
    internal var target: String? = null

    /** The last conversations shown (newest 8), as they were on screen: reopening one has its messages in the first frame. */
    internal val snapshots = SnapshotLru(8)

    /** The phase of the conversation tapped last (see [OpenPhase]). */
    fun openPhase(state: ConversationState = _state.value): OpenPhase? = OpenPhase.of(target, state)

    internal val _attachments = MutableStateFlow<List<PendingAttachment>>(emptyList())
    val attachments: StateFlow<List<PendingAttachment>> = _attachments.asStateFlow()

    /** The read of each chip's file, started the moment it is picked: the chip spins until READY (SPEC §13.1). */
    internal val _attachmentLoads = MutableStateFlow<Map<String, AttachmentLoad>>(emptyMap())
    val attachmentLoads: StateFlow<Map<String, AttachmentLoad>> = _attachmentLoads.asStateFlow()
    /** The bytes already read, kept (within [ATTACH_CACHE_BYTES]) so the send does not read them twice. */
    internal val attachmentCache = mutableMapOf<String, AttachmentBytes>()
    internal val attachmentReads = mutableMapOf<String, Job>()
    /** SPEC §666: pictures just sent, by `localKey`; bounded by [AttachmentPreviewRules.MAX_LOCAL_TOTAL_BYTES], oldest out first, never persisted. */
    internal val sentPreviews = LinkedHashMap<String, ByteArray>()
    /** The host's way to tell the person that a picked file could not be read; null = no host listening. */
    var onAttachmentReadFailed: ((PendingAttachment) -> Unit)? = null

    /** The user message being edited (its text is in the composer). */
    internal val _editing = MutableStateFlow<UiMessage?>(null)
    val editing: StateFlow<UiMessage?> = _editing.asStateFlow()

    /** SPEC §350: the message the next turn answers (the composer's chip) and the conversation it was chosen in. */
    data class ReplyDraft(val conversationId: String, val quote: io.github.enricof64.eri.shared.history.ReplyRef)

    internal val _replyTo = MutableStateFlow<ReplyDraft?>(null)
    val replyTo: StateFlow<ReplyDraft?> = _replyTo.asStateFlow()

    /** The bubble flashing after a tap on a quote (SPEC §350.3, ~1.5 s); null = none. */
    private val _highlight = MutableStateFlow<String?>(null)
    val highlight: StateFlow<String?> = _highlight.asStateFlow()

    /** Text another app put in the composer (ERI Note: «ask about this note»); the user sends it. */
    internal val _draft = MutableStateFlow<String?>(null)
    val draft: StateFlow<String?> = _draft.asStateFlow()

    internal val _reasoning = MutableStateFlow(false)
    val reasoning: StateFlow<Boolean> = _reasoning.asStateFlow()

    /** SPEC §842: this chat's Style stop (-2..2) as the person (or the chat, or its project) set it; null = none chosen. */
    internal val _style = MutableStateFlow<Int?>(null)

    internal val _reasoningLevel = MutableStateFlow<String?>(null)
    /** The reasoning level chosen for the open conversation / new chat (null = the model's default). */
    val reasoningLevel: StateFlow<String?> = _reasoningLevel.asStateFlow()

    /**
     * The «Deep Search» toggle (SPEC §29.1): ON = the next message is sent as a
     * deep research. One-shot: it turns itself off once that message is sent,
     * and on opening another chat — a research is a long background job, the
     * follow-ups about its report are normal turns.
     */
    internal val _deepSearch = MutableStateFlow(false)
    val deepSearch: StateFlow<Boolean> = _deepSearch.asStateFlow()

    /**
     * The composer's «Generate image» mode (SPEC §712): what the server offers, whether it is on and the model picked.
     * One-shot like [deepSearch]: the next message is the picture's prompt, then it turns itself off (the «yes» to a
     * paid model's confirmation is an ordinary message).
     */
    internal val _imageMode = MutableStateFlow(ImageModeUi())
    val imageMode: StateFlow<ImageModeUi> = _imageMode.asStateFlow()

    /** Approval cards of the open conversation (SPEC §26.3). */
    internal val _approvals = MutableStateFlow(InlineApprovalsUi())
    val approvals: StateFlow<InlineApprovalsUi> = _approvals.asStateFlow()

    /** SPEC §915: the chat boards of the open conversation (latest snapshot of each); see ConversationVmBoard.kt. */
    internal val _boards = MutableStateFlow(BoardUi())
    val boards: StateFlow<BoardUi> = _boards.asStateFlow()
    /** Boards already asked for (a stored `board` entry is read once; a failed read is asked again on a later draw). */
    internal val boardAsked = mutableSetOf<String>()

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

    internal val _modelChoice = MutableStateFlow(ModelChoiceState())
    val modelChoice: StateFlow<ModelChoiceState> = _modelChoice.asStateFlow()

    /** SPEC §37.3: the person's defaults for NEW chats (reasoning, level, model), from the server. */
    internal var chatDefaults: io.github.enricof64.eri.shared.history.ChatPrefs? = null
    /** A new chat is on screen (not an opened conversation) … */
    internal var inNewChat = true
    /** … and the person changed its toggles/model: the defaults no longer apply. */
    internal var touchedNewChat = false

    /** The «Ragiona» and level chips above the composer (SPEC §37.3.1). */
    val thinkingUi: StateFlow<ThinkingUi> = combine(_modelChoice, _reasoning, _reasoningLevel, _style) { mc, r, l, st ->
        ChatModels.withStyle(ChatModels.thinkingUi(mc, r, l, reasoningModel), mc, st)
    }.stateIn(viewModelScope, SharingStarted.Eagerly, ThinkingUi())
    /** The phone model's own name, as ERI Brain reports it (for the label stored with its answers). */
    internal var localModelName: String? = null
    /** Conversations (or [ChatModels.NEW_CHAT]) where a paid model was confirmed: asked once each. */
    internal var paidConfirmed: Set<String> = emptySet()

    internal val _events = MutableSharedFlow<ConversationEvent>(extraBufferCapacity = 8, onBufferOverflow = BufferOverflow.DROP_OLDEST)
    val events: SharedFlow<ConversationEvent> = _events.asSharedFlow()

    internal val connectLock = Mutex()
    internal var connection: AssistTransport? = null
    internal var reader: Job? = null
    internal var sessionId: String? = null
    // SPEC §713 (B2): the temporary chat's gate (`ready.ephemeral`), its status, and the window of a lost connection
    internal var tempReady: kotlinx.coroutines.CompletableDeferred<Unit>? = null
    internal val _temporaryStatus = MutableStateFlow(TemporaryStatus())
    val temporaryStatus: StateFlow<TemporaryStatus> = _temporaryStatus.asStateFlow()
    internal var temporaryExpiry: Job? = null
    internal val _phoneRequest = MutableStateFlow<PhoneRequest?>(null)
    /** SPEC §713 (B8): a phone action waiting for the person's yes; null = none. */
    val phoneRequest: StateFlow<PhoneRequest?> = _phoneRequest.asStateFlow()
    internal var phoneAnswer: kotlinx.coroutines.CompletableDeferred<Boolean>? = null
    internal var temporaryLostAt = -1L
    private var loadJob: Job? = null
    internal var reattachJob: Job? = null
    internal var localJob: Job? = null
    internal var regenJob: Job? = null
    /**
     * SPEC §217/§219: the phone's answers to the server's `device_action`s that may not have
     * reached it (the socket died with the answer in it, or the server restarted first). They
     * are sent again on the next connection, BEFORE `attach`, keyed by the action's `id`
     * (what the server's `suspended.claim` looks up, not the `turn_id`); the turn's end forgets them.
     */
    internal val pendingResults = PendingActionResults()
    /** Results were sent again on this connection: an `action.unexpected` that follows is the answer to that, not a failed turn. */
    internal var resentResults = false
    /** The server said it restarts (`error server.restarting` / close 1012): reattach longer, with jitter. */
    internal var restartNoticed = false
    internal val restartBackoff = Backoff()
    /**
     * SPEC §217: the turn a restart cut, found by `turn_state` (`error: interrupted`) among the messages the
     * outbox still holds. «Retry» sends it again with the SAME turn id and exactly the same text (§218.2).
     */
    internal var interruptedEntry: OutboxEntry? = null
    /**
     * The app is on screen ([onForeground] / [onBackground]). In the background
     * a detached turn is left alone: the server notifies its answer only when
     * no client is attached (SPEC §16.8), and the phone may not reach the
     * network anyway — failures there must not end in an error.
     */
    internal var inForeground = true
    /** Last reachability reported by [onConnectivity]. */
    internal var networkUp = true
    internal val canReconnectNow: Boolean get() = inForeground && networkUp
    internal val pendingSync = offline?.let { PendingSync(source, it.queue) }

    init {
        if (temporaryMode) requireTemporaryDeps(source, cache, outboxStore, chatPrefsStore, choiceStore, offline, offlineQueue)
        // what is on screen, for the notifications (push/ChatFocus): no system
        // notification for this conversation, and opening it clears the one shown
        if (!temporaryMode) viewModelScope.launch {
            _state.map { s -> s.conversation?.id?.takeUnless { it.startsWith(PendingTurn.LOCAL_PREFIX) } }
                .distinctUntilChanged()
                .collect { ChatFocus.focus.setViewing(it) }
        }
        // a push about this conversation that was not shown: reload it
        if (!temporaryMode) viewModelScope.launch {
            ChatFocus.refresh.collect { cid -> if (_state.value.conversation?.id == cid) open(cid, refresh = true) }
        }
        viewModelScope.launch { _attachments.collect { syncAttachmentLoads(it) } }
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
            _style.value = null
            _deepSearch.value = false
            _imageMode.update { it.copy(active = false) }
            resetModelChoice()
            choiceStore?.get(id)?.let { m -> _modelChoice.update { it.copy(selected = ChatModels.validSelection(it.models, m, it.localModel)) } }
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

    /** The person leaves the open chat for the list (a host with a list over the chat): loads stop, drafts and cards go; the chat stays as it is. */
    fun leave() {
        loadJob?.cancel()
        reattachJob?.cancel()
        target = null
        _editing.value = null
        _replyTo.value = null
        _highlight.value = null
        _approvals.value = InlineApprovalsUi.cleared()
        _state.value = ConversationState(offlineRoute = _state.value.offlineRoute)
    }

    /** Loads [id] again (retry after an error, back online). */
    fun reload() {
        val id = _state.value.conversation?.id ?: return
        target = id
        _state.update { it.copy(loading = true, error = null) }
        loadJob?.cancel()
        loadJob = viewModelScope.launch { load(id) }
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

    // ── the temporary chat as a view model of its own (SPEC §713, plan B3): held here, never saved ──
    private val _temporaryVm = MutableStateFlow<ConversationViewModel?>(null)
    val temporaryVm: StateFlow<ConversationViewModel?> = _temporaryVm.asStateFlow()

    /** «Nuova chat temporanea» on the shared pane: ends the one on screen, if any, and opens a new one. */
    fun startTemporaryVm() {
        // SPEC §713: a temporary chat starts from a NEW chat only; a chat that has history is never turned into one
        if (_temporaryVm.value == null && (_state.value.conversation != null || _state.value.messages.isNotEmpty())) return
        _temporaryVm.value?.endTemporary()
        _temporaryVm.value = newTemporaryViewModel()
    }

    fun closeTemporaryVm() {
        _temporaryVm.value?.endTemporary()
        _temporaryVm.value = null
    }

    /** Ends and drops the temporary chat, if any (the name the hosts use). */
    fun closeTemporaryChat() = closeTemporaryVm()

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
        _style.value = null
        _deepSearch.value = false
        _imageMode.update { it.copy(active = false) }
        loadImageModels()      // a space switch starts a new chat: the work space answers «not offered»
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
        draftKey = newTurnId()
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
    internal var pendingShare: TurnShare? = null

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

    /**
     * SPEC §842: a pick of the Style slider. Only the stop's id is kept and sent; the server maps it to a temperature.
     * It is stored on the chat (so the next turn, another device and a regeneration use it); a new chat carries it when
     * it is created.
     */
    fun setStyle(stop: Int) {
        touchedNewChat = true
        _style.value = stop
        if (_state.value.conversation?.id?.startsWith(PendingTurn.LOCAL_PREFIX) == false) patch(ConversationPatch(style = stop))
    }

    /** Set the reasoning level for this conversation. */
    fun setReasoningLevel(level: String) {
        touchedNewChat = true
        _reasoningLevel.value = level
        _state.value.conversation?.id?.takeUnless { it.startsWith(PendingTurn.LOCAL_PREFIX) }
            ?.let { reasoningStore.setLevel(it, level) }
    }

    /** The «Deep Search» toggle: for the next message only (see [deepSearch]). */
    fun setDeepSearch(on: Boolean) {
        _deepSearch.value = on
        if (on) _imageMode.update { it.copy(active = false) }
    }

    /** «Genera immagine» in the «+» menu (SPEC §712): for the next message only; not with attachments, not instead of a research. */
    fun setImageMode(on: Boolean) {
        if (on && (!_imageMode.value.offered || _attachments.value.isNotEmpty())) return
        _imageMode.update { it.copy(active = on) }
        if (on) _deepSearch.value = false
    }

    /** The image model picked in the mode's selector; ignored if the server does not list it. */
    fun selectImageModel(id: String) {
        _imageMode.update { m -> if (m.offer.models.any { it.id == id }) m.copy(picked = id) else m }
    }

    /** Asks the server whether «Generate image» is offered to this person and with which models; any failure = not offered. */
    fun loadImageModels() {
        val src = models ?: return
        viewModelScope.launch {
            val offer = try {
                src.imageModels()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                io.github.enricof64.eri.shared.history.ImageModelOffer()
            }
            _imageMode.update { m ->
                val keep = m.picked?.takeIf { p -> offer.models.any { it.id == p } }
                m.copy(offer = offer, picked = keep, active = m.active && offer.offered)
            }
        }
    }

    /** The host's way to tell the person that files were dropped (too many, too big); null = no host listening. */
    var onAttachmentIssues: ((Set<AttachmentRules.Issue>) -> Unit)? = null

    fun addAttachments(items: List<PendingAttachment>) {
        // a picture prompt carries no attachments: adding one leaves the image mode
        if (items.isNotEmpty()) _imageMode.update { it.copy(active = false) }
        // the same rules as the picker (count, size, duplicates), and the person hears about what was left out
        val r = AttachmentRules.add(_attachments.value, items)
        _attachments.value = r.list
        if (r.issues.isNotEmpty()) onAttachmentIssues?.invoke(r.issues)
    }

    fun removeAttachment(id: String) { _attachments.update { l -> l.filterNot { it.id == id } } }

    fun startEdit(m: UiMessage) {
        if (temporaryMode && (!tempTree.canBranch(m) || _state.value.busy)) return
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

    /** SPEC §838: the person finished a secure card. The turn has no text of its own: the server writes the note from the card row; [shown] is what the bubble says. */
    fun sendSecretCardFollowUp(cardId: String, shown: String): Boolean =
        sendTurn("", null, withFiles = false, secretCardId = cardId, shown = shown)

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

    /**
     * A PDF the person sent in the chat: its stored copy is downloaded (token in the header, never a link handed to the browser)
     * and shown by the same viewer as a cited document. Too large, not a PDF or an error: a notice, nothing opens.
     */
    fun openAttachmentPdf(a: HistoryAttachment) {
        val id = a.id?.takeIf { a.available && it.isNotBlank() } ?: return
        pdfJob?.cancel()
        _pdfView.value = PdfView(a.name, null)
        pdfJob = viewModelScope.launch {
            try {
                val bytes = source.attachmentBytes(id, false)
                if (!PdfAttachments.acceptable(bytes)) throw IllegalStateException("not a usable PDF")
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
        loadImageModels()
        val src = models ?: return
        viewModelScope.launch {
            val modelList = try {
                src.chatModelList()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // keep what is already loaded (the last good list stays usable); with nothing, show the pill disabled until the next try
                _modelChoice.update { if (it.models.isEmpty()) it.copy(registryFailed = true) else it }
                return@launch
            }
            AttachmentRules.configure(modelList.attachments?.maxFiles, modelList.attachments?.maxBytes)
            _modelChoice.update { it.copy(registryFailed = false, models = modelList.results, auto = modelList.auto, defaultModel = modelList.defaultModel, spaceScoped = modelList.spaceScoped, surface = modelList.surface ?: io.github.enricof64.eri.shared.history.PickerSurface.CHAT, selected = ChatModels.validSelection(modelList.results, it.selected, it.localModel)) }
            applyDefaults()
        }
        viewModelScope.launch {
            val pins = try { src.pinnedModels() } catch (e: CancellationException) { throw e } catch (_: Exception) { return@launch }
            _modelChoice.update { it.copy(pins = pins) }
        }
    }

    /** SPEC §73.3: pins or unpins a cloud model from the picker; shown at once, saved on the server, put back if that fails. */
    fun togglePin(id: String) {
        val src = models ?: return
        val before = _modelChoice.value
        val next = ModelPins.toggle(before.models, before.pins, id)
        _modelChoice.update { it.copy(pins = next) }
        viewModelScope.launch {
            try {
                val stored = src.setPinnedModels(next)
                if (stored != null) _modelChoice.update { it.copy(pins = stored) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                _modelChoice.update { it.copy(pins = before.pins) }
            }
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
        _state.value.conversation?.id?.takeUnless { it.startsWith(PendingTurn.LOCAL_PREFIX) }?.let { choiceStore?.set(it, _modelChoice.value.selected) }
    }

    /** The user accepted the paid model: the pending turn goes, and this conversation is not asked again. */
    fun confirmPaid() {
        val c = _modelChoice.value.confirm ?: return
        if (c.secondOpinion) {
            // not a turn on this model: nothing is remembered as «this chat uses it»
            _modelChoice.update { it.copy(confirm = null) }
            askSecondOpinion(c.model.id, confirmed = true, question = c.question)
            return
        }
        paidConfirmed = paidConfirmed + ChatModels.key(_state.value.conversation?.id)
        _modelChoice.update { it.copy(confirm = null) }
        when {
            c.regenerate != null -> regenerate(c.regenerate)
            c.text != null -> if (sendTurn(c.text, c.askAnswer, withFiles = c.askAnswer == null)) _draft.value = "" // empties the composer
        }
    }

    fun dismissPaid() = _modelChoice.update { it.copy(confirm = null) }

    /**
     * SPEC §193.2: «Chiedi un secondo parere a …» — another model, an API model of the person's, gives an independent
     * opinion on this conversation, without changing the chat's model; the answer joins the chat labelled with its name.
     * Asks the paid confirmation first (the same dialog as a paid turn).
     */
    fun askSecondOpinion(modelId: String, confirmed: Boolean = false, question: String = "") {
        val s = _state.value
        val cid = s.conversation?.id ?: return
        if (s.offlineCopy || cid.startsWith(PendingTurn.LOCAL_PREFIX)) return
        val m = _modelChoice.value.models.firstOrNull { it.id == modelId && it.paid && it.available } ?: return
        if (!confirmed) {
            _modelChoice.update { it.copy(confirm = PaidConfirm(m, secondOpinion = true, question = question)) }
            return
        }
        val label = m.label.ifBlank { m.id } + " …"
        _events.tryEmit(ConversationEvent.Notice(label))
        // A working bubble (the same «now» line as a normal turn) until the opinion arrives: the call is one long request.
        val placeholder = "${UiMessage.LOCAL_PREFIX}a-$SECOND_OPINION_TURN"
        _state.update { st ->
            st.copy(
                messages = st.messages.filterNot { it.id == placeholder } +
                    UiMessage(placeholder, Role.ASSISTANT, "", streaming = true, turnId = SECOND_OPINION_TURN),
                status = label, statusFresh = true, turnStartedAt = nowMs(),
            )
        }
        viewModelScope.launch {
            try {
                source.secondOpinion(cid, modelId, question.trim())
                reloadKeepingLive(cid)
                refreshPaidTotal(cid)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _events.tryEmit(ConversationEvent.Notice(describe(e)))
            } finally {
                _state.update { st ->
                    val rest = st.messages.filterNot { it.id == placeholder }
                    if (st.busy) st.copy(messages = rest)
                    else st.copy(messages = rest, status = null, statusFresh = false, turnStartedAt = 0)
                }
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

    /**
     * The shared reachability changed (ChatHome feeds it). Offline: ask the
     * local brain whether it can answer. Online again: store the queued
     * offline turns on the server, then show the server's copy.
     */
    fun onConnectivity(online: Boolean) {
        val wasUp = networkUp
        networkUp = online
        if (online && !wasUp) {
            resumeDetachedTurn()
            // the registry may have failed (or never been asked) while there was no network: ask again on reconnect
            if (_modelChoice.value.registryFailed || _modelChoice.value.models.isEmpty()) loadModels()
        }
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

    /** A paid model is selected and not confirmed yet for this chat: the voice mode waits for a typed turn. */
    fun needsPaidConfirmation(): Boolean = paidToConfirm() != null

    /**
     * The conversation a voice chat speaks into: the open one, or a new chat
     * created now (with its project, agent and folders) so the first spoken
     * turn already lands in it.
     */
    suspend fun voiceChatConversation(): String = ensureConversation()

    /** This view model is a temporary chat (SPEC §713): its voice uses [voiceTemporarySession], never [voiceChatConversation]. */
    val isTemporaryChat: Boolean get() = temporaryMode

    /** The temporary chat's session id: its text socket is opened (and confirmed `ephemeral`) first, so the voice socket can take the same one up. */
    suspend fun voiceTemporarySession(): String {
        check(temporaryMode) { "not a temporary chat" }
        connected()
        awaitTemporaryReady()
        return sessionId ?: throw TemporaryRefused(io.github.enricof64.eri.chat.temporary.TemporaryEnd.SERVER_CANNOT, null)
    }

    /** Read at every spoken turn: this chat, and the model of the «Reason» toggle / selector right now. */
    fun voiceTurnOptions(): TurnOptions {
        val tm = turnModel()
        // a temporary chat: no conversation, and the branch on screen is named on every turn (SPEC §713.15)
        if (temporaryMode) return TurnOptions(model = tm.model, thinking = tm.thinking, reasoningLevel = tm.reasoningLevel,
            parentId = tempTree.tip(_state.value.messages))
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

        override fun finished(turnId: String, messageId: String?) {
            if (temporaryMode) {
                // the answer's id is the server's own (`e-…`); nothing is reloaded, there is nothing stored (SPEC §713.8)
                _state.update { st ->
                    val named = st.messages.map { if (it.turnId == turnId && it.role == Role.ASSISTANT) it.copy(streaming = false, id = messageId ?: it.id) else it }
                    // `heard` raised busy/turnId; nothing is reloaded here, so the turn ends here (else the composer stays blocked)
                    val ended = if (st.turnId == turnId) st.copy(messages = named, busy = false, turnId = null, status = null, statusFresh = false) else st.copy(messages = named)
                    tempTree.finish(ended, turnId)
                }
                return
            }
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
        if (temporaryMode) temporaryForeground()
        _temporaryVm.value?.onForeground()
        // SPEC §197: a key added while the app was away brings its models; also refreshes the phone's own
        loadModels()
        if (!temporaryMode) ChatFocus.focus.setForeground(true)
        startDeferredTimers()
        val s = _state.value
        val cid = s.conversation?.id ?: return
        sendView(cid, visible = true)
        if (!s.loading && !s.offlineCopy) watchLive(cid)
        // with no socket nothing replays the cards asked meanwhile, and a socket that stayed open while
        // the app was away may have missed them: ask over REST either way (SPEC §47.2); merged by id
        if (!s.loading && !s.offlineCopy) viewModelScope.launch { refreshPendingApprovals(cid) }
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
    internal var liveJob: Job? = null

    /** The last turn this screen saw end: `GET …/turn` may still call it streaming for a moment. */
    internal var endedTurnId: String? = null

    /** The app left the screen: a socket that closes from now on waits for [onForeground]. */
    fun onBackground() {
        inForeground = false
        if (temporaryMode) temporaryBackground()
        _temporaryVm.value?.onBackground()
        if (!temporaryMode) ChatFocus.focus.setForeground(false)
        // the server pushes the approvals shown here instead (SPEC §26.3)
        sendView(_state.value.conversation?.id, visible = false)
    }

    // ── the phone's Clock timer (SPEC §33) ──────────────────────────────────

    internal var startingDeferred = false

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
        val decider = approvalDecider ?: return
        val card = _approvals.value.cards.firstOrNull { it.id == id } ?: return
        if (!decider.canDecide(card)) return
        viewModelScope.launch { decider.decide(card, approve, remember) }
    }

    private val approvalDecider by lazy {
        decideApproval?.let { call ->
            io.github.enricof64.eri.chatui.approval.ApprovalDecider(get = { _approvals.value }, set = { f -> _approvals.update(f) }, call = call)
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

    /** A new answer to the last question of the active branch, as a sibling of [assistant]. */
    fun regenerate(assistant: UiMessage) {
        val s = _state.value
        if (temporaryMode) {
            // SPEC §713.15: the same question again under the same parent, as a sibling; nothing is stored
            val q = tempTree.regenerateOf(assistant.id) ?: return
            if (s.busy || assistant.role != Role.ASSISTANT || !tempTree.canBranch(assistant)) return
            _editing.value = q
            sendTurn(q.text, null, withFiles = false)
            return
        }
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

    /** Shows the alternative [toId] of a message ("‹ 2/3 ›"): its branch becomes the active one. */
    fun switchBranch(toId: String) {
        val s = _state.value
        if (temporaryMode) {
            if (!s.busy) { _editing.value = null; _state.update { tempTree.switchTo(it, toId) } }
            return
        }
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

    /** SPEC §666: the bytes of a picture just sent from this device (memory only), under the key of its `localKey`; null = gone. */
    fun sentPreview(key: String): ByteArray? = sentPreviews[key]

    /** SPEC §313: the bytes of a stored attachment for the bubble thumbnail (`thumb`) or the viewer. */
    suspend fun attachmentBytes(id: String, thumb: Boolean): ByteArray = source.attachmentBytes(id, thumb)

    /** SPEC §313: the signed URL of a stored attachment, to hand to the system (throws when it is gone). */
    suspend fun attachmentUrl(id: String): String = source.attachmentUrl(id)

    // ── conversation actions (top bar) ──────────────────────────────────────

    fun rename(title: String) {
        val t = title.trim()
        if (t.isNotEmpty()) patch(ConversationPatch(title = t))
    }

    fun setPinned(pinned: Boolean) { patch(ConversationPatch(pinned = pinned)) }

    fun setArchived(archived: Boolean) { patch(ConversationPatch(archived = archived)) }

    /** Moves the open chat and answers with it as the server has it (its space may have changed). Throws on failure. */
    suspend fun moveToProjectNow(projectId: String?): io.github.enricof64.eri.shared.history.HistoryConversation {
        val cid = _state.value.conversation?.id ?: error("no conversation")
        val updated = source.patchConversation(cid, ConversationPatch(project = projectId?.let { ProjectTarget.Into(it) } ?: ProjectTarget.None))
        _state.update { it.copy(conversation = updated) }
        bus.updated(updated)
        return updated
    }

    fun moveToProject(projectId: String?) {
        patch(ConversationPatch(project = projectId?.let { ProjectTarget.Into(it) } ?: ProjectTarget.None))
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

    /** A host that owns the scope lets go of the chat socket itself (the scope is not cancelled with a screen). */
    fun release() {
        closeTemporaryChat()
        reattachJob?.cancel()
        val c = connection
        connection = null
        reader?.cancel()
        if (c != null) MainScope().launch { withContext(NonCancellable) { runCatching { c.close() } } }
    }

    override fun onCleared() {
        closeTemporaryChat()
        reattachJob?.cancel()
        val c = connection
        connection = null
        reader?.cancel()
        if (c != null) {
            // viewModelScope is already cancelled here: close on a short-lived scope.
            MainScope().launch { withContext(NonCancellable) { runCatching { c.close() } } }
        }
    }

    internal fun Throwable.isNetwork() = this is BrainApiException && isNetwork

    companion object {
        /** Turn key of the «working» bubble shown while a second opinion is being written. */
        private const val SECOND_OPINION_TURN = "second-opinion"
        /** SPEC §350.2: `reply_to` names a message the server does not find in this conversation. */
        const val ERROR_REPLY_NOT_FOUND = "history.reply_not_found"
        const val HIGHLIGHT_MS = 1500L
        private const val MAX_REVEAL_PAGES = 40
        private const val REVEAL_PAGE_TIMEOUT_MS = 15_000L

        /** `hello.client` of this app (SPEC §16.5): its turns are `chat` conversations. */
        const val CHAT_CLIENT = "chat"

        internal const val TITLE_POLL_MS = 3_000L

        /** SPEC §156: the largest original PDF the app downloads to show it. */
        const val PDF_MAX_BYTES = 50 * 1024 * 1024

        /** Brain-cache snippets asked for an offline turn (the prompt budget trims them further). */
        internal const val CACHE_SNIPPETS = 8

        /** SPEC §153.1: how often a chat with background work pending checks `GET …/turn`. */
        internal const val LIVE_POLL_MS = 12_000L

        /** Re-attach attempts after the socket closed mid-turn: immediately, then 1 and 2 s. */
        const val REATTACH_TRIES = ReattachPolicy.TRIES

        /** Bytes kept from the early read of the chips; a larger file is read again at send (one at a time, as before). */
        const val ATTACH_CACHE_BYTES = 32L * 1024 * 1024

        /** SPEC §217: the server announced a restart: about a minute and a half of jittered back-off (cap 30 s). */
        const val RESTART_REATTACH_TRIES = 8

    }
}

