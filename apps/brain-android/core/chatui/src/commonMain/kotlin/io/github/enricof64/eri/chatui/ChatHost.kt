// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.MessageRules
import io.github.enricof64.eri.chat.conversation.ReplyQuote
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.conversation.dropConnection
import io.github.enricof64.eri.chat.conversation.paidToConfirm
import io.github.enricof64.eri.chat.conversation.sendTurn
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.secret_card_sent
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.ConversationListPage
import io.github.enricof64.eri.shared.history.ConversationPatch
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsProtocol
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlin.uuid.ExperimentalUuidApi
import kotlin.uuid.Uuid

private const val SEARCH_DEBOUNCE_MS = 300L

/** The two halves of one list read (the pinned rows, the page) are asked within this many seconds of each other. */
private const val PAIR_SECONDS = 5.0

/** A quote older than this many pages of 40 is given up on (a runaway chat must not be paged through for a tap). */
private const val MAX_QUOTE_PAGES = 40

/** Why the unlock in front of an approve did not go through. */
enum class ApprovalNotice { NO_LOCK, UNLOCK_FAILED }

/** The chat list: loading, loaded, or why not (and whether the server was simply unreachable). */
data class ChatListState(
    val items: List<HistoryConversation> = emptyList(),
    val loading: Boolean = false,
    /** The list was loaded at least once (an empty list is then «no chats yet», not «not loaded»). */
    val loaded: Boolean = false,
    val error: String? = null,
    /** [error] is a network failure: the screen says «offline», not just «error». */
    val offline: Boolean = false,
    /** What the search field holds; blank = the whole list. */
    val query: String = "",
    /** A search is on the way (the list below is still the previous one). */
    val searching: Boolean = false,
    /** A pin / rename / archive / delete that failed (short, localised); cleared by the next list load. */
    val actionError: String? = null,
    /** The All / Chat / Voice / Code segment (only shown when the backend supports filters). */
    val filter: ChatListFilter = ChatListFilter.ALL,
    /** Whose chats (SPEC §390): all, mine or shared with me. */
    val scope: io.github.enricof64.eri.shared.history.ConversationScope = io.github.enricof64.eri.shared.history.ConversationScope.ALL,
    /** One of the categories the segment has no room for (WhatsApp, secretary, API, imported); null = none. */
    val category: io.github.enricof64.eri.shared.history.ChatCategory? = null,
    /** SPEC §432: the agents whose chats are listed (the assistant is `none`); empty = every chat. Kept on the device. */
    val agents: Set<String> = emptySet(),
    /** The rows are the offline copy (the server could not be reached): the screen says so and they are not edited. */
    val fromCache: Boolean = false,
) {
    /** The segment, the scope and the extra category as one value. */
    val view: ChatListView get() = ChatListView(filter, scope, category, agents)
}

/** Everything the chat screens draw. */
data class ChatScreenState(
    val list: ChatListState = ChatListState(),
    val conversation: ConversationState = ConversationState(),
    /** The conversation screen is on top of the list. */
    val open: Boolean = false,
    /** Set when the open conversation could not be loaded (network or server). */
    val openOffline: Boolean = false,
    /** A message the server never got comes back here, into the composer, so it is not lost. */
    val handBack: String? = null,
    /** A new chat started from a project or an agent says where it will be filed («Project · Agent»); null = a plain new chat. */
    val newIn: String? = null,
)

/**
 * The host of ERI Chat on iOS (and of ERI Brain's Chat tab): it owns the two shared view models, [history] (the list) and [conv]
 * (the open chat, its socket, the turn in flight, drafts, attachments, approvals, the composer's choices), and derives the
 * screens' [state] from them. What it keeps is the platform's: work spaces around a chat, the unlock in front of an approval,
 * the pickers, dictation, the offline queue's cancel and retry, mail cards, focus, the panel and web requests. The logic of
 * the chat itself is `ConversationViewModel` and `HistoryViewModel`, the same code Android runs (SPEC 679).
 */
class ChatHost(
    private val backend: ChatBackend,
    private val scope: CoroutineScope,
    private val hello: () -> ClientMessage.Hello,
    private val describe: (Throwable) -> String,
    private val connectionLost: String,
    private val reconnectFailed: String = connectionLost,
    /** Another module's voice path; null = no microphone button. */
    val voice: ChatVoiceHook? = null,
    /** The email cards of this chat (SPEC §281); null = this host draws none and does not declare them. */
    val mailCards: io.github.enricof64.eri.chatui.mailcard.MailCardRegistry? = null,
    /** The secure setup cards of this chat (brain-assist SPEC §838); null = this host draws none and does not declare them. */
    val secretCards: io.github.enricof64.eri.chatui.secretcard.SecretCardRegistry? = null,
    /** The composer's model picker, thinking selector, Deep Search, ring and cost: off unless the host asks (iOS Chat does). */
    composerPrefs: io.github.enricof64.eri.chatui.composer.ComposerPrefs? = null,
    /** The platform's microphone (and later pickers) for the composer; null = no dictation. */
    val tools: io.github.enricof64.eri.chatui.composer.ComposerTools? = null,
    /** The unlock in front of an «Approve» in the chat (once per call, never for «Deny»); null = this host cannot approve here. */
    private val approvalGate: io.github.enricof64.eri.chatui.code.ApprovalGate? = null,
    @OptIn(ExperimentalUuidApi::class)
    private val newTurnId: () -> String = { Uuid.random().toString() },
    /** [describe] with the action that failed («Invio del messaggio: …»); null = [describe]. */
    private val describeWhat: ((Throwable, io.github.enricof64.eri.shared.net.ChatErrorWhat) -> String)? = null,
    /** A turn's error code said in words (null result = keep the server's note); null = the server's note always. */
    private val describeFrame: ((String) -> String?)? = null,
    /** The sentence for a quoted message the server no longer finds (SPEC §350.2); blank = the server's note. */
    private val replyNotFound: String = "",
    /** Offline copy and the queue of messages written without a connection (ERI Chat on iOS, SPEC §392); null = none, nothing changes. */
    val offline: io.github.enricof64.eri.chatui.offline.OfflineModel? = null,
    /** Last-seen times of the chats, for the «unread» dot (the device's storage on iOS); memory-only by default. */
    private val seenStore: ChatSeenStore = MemoryChatSeenStore(),
    /** The device clock in seconds, for «seen» marks. */
    private val nowSeconds: () -> Double = { kotlin.time.Clock.System.now().epochSeconds.toDouble() },
    /** The phone's timer and location for the server's `device_action` (SPEC §400); null = none declared, none answered. */
    val deviceTools: io.github.enricof64.eri.chatui.phone.ChatDeviceTools? = null,
    /** Where focus mode is remembered (the device's storage on iOS); memory-only by default. */
    focusStore: io.github.enricof64.eri.chatui.focus.FocusStore? = null,
    /** Where the agent filter of the list is remembered (the device's storage on iOS, SPEC §432); memory-only by default. */
    private val agentFilterStore: io.github.enricof64.eri.shared.history.AgentFilterStore = io.github.enricof64.eri.shared.history.MemoryAgentFilterStore(),
    /** Messages sent and not yet stored by the server (SPEC §16.8.1, §714): the device's storage on iOS; memory-only by default. */
    private val outboxStore: io.github.enricof64.eri.chat.conversation.OutboxStore = io.github.enricof64.eri.chat.conversation.MemoryOutboxStore(),
    /** The device copy of the user's chat preferences (SPEC §37.3, §714); memory-only by default. */
    private val chatPrefsStore: io.github.enricof64.eri.chat.conversation.ChatPrefsStore = io.github.enricof64.eri.chat.conversation.MemoryChatPrefsStore(),
) : io.github.enricof64.eri.chatui.offline.PendingController {
    private fun say(e: Throwable, what: io.github.enricof64.eri.shared.net.ChatErrorWhat): String = describeWhat?.invoke(e, what) ?: describe(e)

    /** The messages waiting to be sent, all chats (empty on a host without [offline]). */
    val offlinePending: StateFlow<List<io.github.enricof64.eri.chatui.offline.PendingMessage>> =
        offline?.pending ?: MutableStateFlow(emptyList<io.github.enricof64.eri.chatui.offline.PendingMessage>()).asStateFlow()

    /** The composer's controls (model picker, thinking selector, Deep Search, context ring, cost) are offered: the host gave a place to remember them. */
    val composerEnabled: Boolean = composerPrefs != null

    /** The models the composer offers, the one picked, the paid-model question and what the chat cost (the conversation view model's). */
    val modelChoice: StateFlow<io.github.enricof64.eri.chat.conversation.ModelChoiceState> get() = conv.modelChoice

    /** The thinking selector: its options, the one chosen, and whether it is locked. */
    val thinkingUi: StateFlow<io.github.enricof64.eri.chat.conversation.ThinkingUi> get() = conv.thinkingUi

    /** «Deep Search»: the NEXT message is a deep research, then it turns itself off. */
    val deepSearch: StateFlow<Boolean> get() = conv.deepSearch

    private val _condenseFailure = MutableStateFlow<io.github.enricof64.eri.chatui.composer.CondenseFailure?>(null)
    /** Why «Condense now» did not go through; null = fine. */
    val condenseFailure: StateFlow<io.github.enricof64.eri.chatui.composer.CondenseFailure?> get() = _condenseFailure
    fun dismissCondenseFailure() { _condenseFailure.value = null }

    /** The archive, the trash and Settings behind the list's menu (ERI Chat on iOS); null on a backend without them. */
    val more: io.github.enricof64.eri.chatui.more.ChatMore? = if (backend.supportsLibrary) io.github.enricof64.eri.chatui.more.ChatMore(
        library = io.github.enricof64.eri.chatui.more.ChatLibraryModel(backend, scope, ::say, onListChanged = { refreshList() }),
        settings = io.github.enricof64.eri.chatui.more.ChatSettingsModel(backend, scope, ::say),
    ) else null

    /** Everything but the list, which [state] derives from [history]. */
    private val _state = MutableStateFlow(ChatScreenState())

    private val _needsYou = MutableStateFlow<io.github.enricof64.eri.shared.needsyou.NeedsYou?>(null)
    /** The «Needs you» card above the chat list (SPEC §421); null = not offered, not loaded or failed to load. */
    val needsYou: StateFlow<io.github.enricof64.eri.shared.needsyou.NeedsYou?> = _needsYou.asStateFlow()
    private var needsYouJob: Job? = null

    /** A row of the card was tapped: a conversation opens; anything else is answered where it lives (the card says what it is). */
    fun openNeedsYou(item: io.github.enricof64.eri.shared.needsyou.NeedsYouItem) {
        when {
            item.action.target == "conversation" && item.action.id.isNotBlank() -> open(item.action.id)
            // SPEC §423: the proposals wait in the Agents page of the side panel (a host without a panel ignores the request)
            item.action.target == "agent_proposals" -> _panelRequest.value = PANEL_PROPOSALS
            // SPEC 437: the rest is answered on the web (a row never does nothing)
            else -> openOnWeb(webSectionOf(item.action.target))
        }
    }

    private val _webRequest = MutableStateFlow<String?>(null)
    /** A web page the host should open in the browser (the card's rows that live only there); the screen opens it and calls [consumeWebRequest]. */
    val webRequest: StateFlow<String?> = _webRequest.asStateFlow()
    fun consumeWebRequest() { _webRequest.value = null }

    private fun openOnWeb(section: String?) {
        scope.launch {
            val base = try { backend.webUrl() } catch (e: CancellationException) { throw e } catch (_: Exception) { null }
            val url = io.github.enricof64.eri.chatui.more.ChatSettingsRules.webUrl(base, section)
            if (url != null) _webRequest.value = url
            else _listExtra.update { it.copy(actionError = say(IllegalStateException("no web address"), io.github.enricof64.eri.shared.net.ChatErrorWhat.LOAD)) }
        }
    }

    private fun webSectionOf(target: String): String? = when (target) {
        "connector" -> "collegamenti"
        "schedule" -> "automazioni"
        "proactive" -> "proattivo"
        else -> null     // approvals and anything new: the web chat itself
    }

    private val _panelRequest = MutableStateFlow<String?>(null)
    /** A page of the side panel another part of the app asks for (today only [PANEL_PROPOSALS]); the panel opens it and calls [consumePanelRequest]. */
    val panelRequest: StateFlow<String?> = _panelRequest.asStateFlow()
    fun consumePanelRequest() { _panelRequest.value = null }

    /** SPEC §809.5: a link `eri-chat://project/<pr_id>` asks the panel to open that project's page; the Projects area reads it and calls [consumePanelRequest]. */
    fun requestProject(brainProjectId: String) {
        if (PROJECT_ID.matches(brainProjectId)) _panelRequest.value = PANEL_PROJECT + brainProjectId
    }

    /**
     * SPEC §832: a link `brain://projects/invites?folder=<id>` (an invitation notification, ERI Chat on iOS) asks the panel for the Projects
     * area: on the invitations waiting for an answer, or on the folder when the person is a member. Only ids travel.
     */
    fun requestProjects(folderId: String?, invites: Boolean) {
        val id = folderId?.takeIf { io.github.enricof64.eri.shared.nav.ChatLink.isValidId(it) }.orEmpty()
        _panelRequest.value = PANEL_PROJECTS + (if (invites) "invites" else "open") + ":" + id
    }

    /** SPEC §809.3: the «Brain» row of a project page hands `brain://project/<id>` to the system (ERI Brain takes it; only an id travels). */
    fun openBrainProject(brainProjectId: String) {
        if (PROJECT_ID.matches(brainProjectId)) _webRequest.value = "brain://project/$brainProjectId?section=brain"
    }

    /** The unlock in front of an «Approve», for the pages that approve outside the chat (the proposals inbox); null = no gate on this host. */
    val deviceGate: io.github.enricof64.eri.chatui.code.ApprovalGate? get() = approvalGate

    private fun refreshNeedsYou() {
        needsYouJob?.cancel()
        needsYouJob = scope.launch {
            try {
                _needsYou.value = backend.needsYou(language)          // null = the server stopped offering it: gone
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                // a failed read keeps what was shown; «could not load» is never «nothing waiting»
            }
        }
    }

    /** Work spaces (SPEC §404): the list's space chips and the work-chat starts; null on a backend without spaces. */
    val spaces: io.github.enricof64.eri.chatui.spaces.ChatSpacesModel? = backend.spaces?.let { io.github.enricof64.eri.chatui.spaces.ChatSpacesModel(it, scope) }

    /** Focus mode of a conversation (SPEC §404.4); null on a backend without the library (ERI Brain's Chat tab). */
    val focus: io.github.enricof64.eri.chatui.focus.ChatFocus? =
        if (backend.supportsLibrary) io.github.enricof64.eri.chatui.focus.ChatFocus(focusStore ?: io.github.enricof64.eri.chatui.focus.MemoryFocusStore()) else null

    /** The work space the next first message creates its chat in (a new chat started from a work project); null = personal. */
    private var pendingSpace: String? = null

    /** The edit and the quote the composer holds (SPEC §350 + the edit of a sent question): a facade over the conversation view model's own. */
    val drafts: MessageDrafts by lazy { MessageDrafts(conv) }

    // ── approvals asked from this conversation (SPEC §26.3, §312) ──
    private val noApprovals = MutableStateFlow(io.github.enricof64.eri.chat.conversation.InlineApprovalsUi())
    /** The approval cards of the open conversation; always empty on a backend without approvals. */
    val approvals: StateFlow<io.github.enricof64.eri.chat.conversation.InlineApprovalsUi> get() = if (backend.supportsApprovals) conv.approvals else noApprovals
    private val _approvalNotice = MutableStateFlow<ApprovalNotice?>(null)
    /** What the last unlock said when it did not go through (no lock on the device, refused). */
    val approvalNotice: StateFlow<ApprovalNotice?> = _approvalNotice.asStateFlow()

    // ── the `animations` preference (SPEC §312.5b): set on the web, read here ──
    private val _animations = MutableStateFlow<String?>(null)
    /** `playful` | `calm` | `off`; null = playful (not loaded, or an older server). The OS reduce-motion still wins. */
    val animations: StateFlow<String?> = _animations.asStateFlow()

    /** Reads the person's chat preferences (the server's; a failure keeps the last known value). */
    fun refreshPrefs() {
        scope.launch {
            val p = try { backend.chatPrefs() } catch (e: CancellationException) { throw e } catch (_: Exception) { return@launch }
            _animations.value = p.animations
        }
    }

    // after every property above exists: a dispatcher that runs at once must find them
    init { refreshPrefs() }

    // ── attachments (photos, files, camera) ──
    /** What goes with the next message (held by the conversation view model, which sends it). */
    val attachments: StateFlow<List<io.github.enricof64.eri.chat.data.PendingAttachment>> get() = conv.attachments
    private val _notices = kotlinx.coroutines.flow.MutableSharedFlow<io.github.enricof64.eri.chatui.composer.AttachmentNotice>(extraBufferCapacity = 4)
    /** Things the person should hear about picking (too many, too big, camera off): shown once by the composer. */
    val attachmentNotices: kotlinx.coroutines.flow.SharedFlow<io.github.enricof64.eri.chatui.composer.AttachmentNotice> = _notices

    fun addAttachments(items: List<io.github.enricof64.eri.chat.data.PendingAttachment>) {
        val r = io.github.enricof64.eri.chat.data.AttachmentRules.add(active._attachments.value, items)
        active._attachments.value = r.list
        val dropped = items.filter { n -> r.list.none { it.uri == n.uri } }
        if (dropped.isNotEmpty()) tools?.release(dropped)
        r.issues.forEach { _notices.tryEmit(if (it == io.github.enricof64.eri.chat.data.AttachmentRules.Issue.TOO_BIG) io.github.enricof64.eri.chatui.composer.AttachmentNotice.TOO_BIG else io.github.enricof64.eri.chatui.composer.AttachmentNotice.TOO_MANY) }
    }

    fun removeAttachment(id: String) {
        val gone = active._attachments.value.filter { it.id == id }
        active._attachments.update { l -> l.filterNot { it.id == id } }
        tools?.release(gone)
    }

    /** The «+» menu: [kind] asks the platform for the picker and adds what comes back. */
    fun pick(kind: io.github.enricof64.eri.chatui.composer.PickKind) {
        val t = tools ?: return
        val room = io.github.enricof64.eri.chat.data.AttachmentRules.maxFiles - active._attachments.value.size
        if (room <= 0) { _notices.tryEmit(io.github.enricof64.eri.chatui.composer.AttachmentNotice.TOO_MANY); return }
        val done: (io.github.enricof64.eri.chatui.composer.PickResult) -> Unit = { r ->
            when (r) {
                is io.github.enricof64.eri.chatui.composer.PickResult.Picked -> addAttachments(r.items)
                io.github.enricof64.eri.chatui.composer.PickResult.CameraDenied -> _notices.tryEmit(io.github.enricof64.eri.chatui.composer.AttachmentNotice.CAMERA_DENIED)
                io.github.enricof64.eri.chatui.composer.PickResult.Failed -> _notices.tryEmit(io.github.enricof64.eri.chatui.composer.AttachmentNotice.FAILED)
                io.github.enricof64.eri.chatui.composer.PickResult.Cancelled -> Unit
            }
        }
        when (kind) {
            io.github.enricof64.eri.chatui.composer.PickKind.PHOTOS -> t.pickPhotos(room, done)
            io.github.enricof64.eri.chatui.composer.PickKind.CAMERA -> t.takePhoto(done)
            io.github.enricof64.eri.chatui.composer.PickKind.FILES -> t.pickFiles(room, done)
        }
    }

    // ── linked folders («Link folder») ──
    /** Folders picked before the first message of a new chat (applied when the chat is created); held by the conversation view model. */
    val newChatFolders: StateFlow<List<io.github.enricof64.eri.shared.history.KnowledgeFolder>> get() = foldersFlow
    private val foldersFlow by lazy { DerivedStateFlow(listOf(conv.state)) { conv.state.value.newChatFolders } }

    /** The picker of «Link folder»; its result is [setFolders]. */
    val folderLink = io.github.enricof64.eri.chatui.composer.FolderLink(scope, load = backend::folders, describe = describe, onDone = ::setFolders)

    /** The chat's own folders: those of the open conversation, or the ones picked for the new chat. */
    fun linkedFolders(s: ChatScreenState, pending: List<io.github.enricof64.eri.shared.history.KnowledgeFolder>) =
        s.conversation.conversation?.knowledgeFolders ?: pending

    fun openFolderPicker() {
        val s = conv.state.value
        folderLink.open(s.conversation?.owner, s.conversation?.knowledgeFolders ?: s.newChatFolders)
    }

    /** Sets the folders of this chat: on the server for an open conversation, kept for the first message of a new one. */
    fun setFolders(folders: List<io.github.enricof64.eri.shared.history.KnowledgeFolder>) {
        conv.setFolders(folders)
    }

    /** Voice into the text field; null when the platform has no microphone for it. */
    val dictation: io.github.enricof64.eri.chatui.composer.ComposerDictation? = tools?.takeIf { it.canDictate }?.let { t ->
        io.github.enricof64.eri.chatui.composer.ComposerDictation(scope, t, transcribe = backend::transcribe, isOffline = ::isNetwork)
    }

    private var openJob: Job? = null
    /** The last read of a chat failed for want of a connection (the open screen then says «offline», not just «error»). */
    private val openNetFail = MutableStateFlow(false)
    /** The space the chat socket was opened for (`hello.space_id` is fixed then, SPEC §404.2). */
    private var connSpace: String? = null

    // after every property above exists: a dispatcher that runs at once must find them
    init {
        offline?.let { o ->
            o.listener = io.github.enricof64.eri.chatui.offline.OfflineListener { cid, key -> offlineSettled(cid, key) }
            // the queue holds personal messages only and goes out in the personal space: it waits while a work chat is the one acting
            o.hold = { backend.spaces?.active() != null || pendingSpace != null }
            o.start()
            // the server answers again: the offline copy on screen becomes the real one
            scope.launch { o.reachable.collect { ok -> if (ok == true) backOnline() } }
        }
    }

    // ── list (derived from the shared HistoryViewModel) ────────────────────

    /** Only what the list needs that the view model does not hold. */
    private data class ListExtra(
        /** A pin / rename / archive / delete / move that failed (short, localised); kept across reloads, cleared by the next edit. */
        val actionError: String? = null,
        /** The last read of the list failed for want of a connection. */
        val netFail: Boolean = false,
        /** The list was read at least once (an empty list is then «no chats yet», not «not loaded»). */
        val loaded: Boolean = false,
    )

    private val _listExtra = MutableStateFlow(ListExtra())

    /** The conversations the list shows change here, and the list view model reads them from here (optimistic edits, deletes). */
    private val bus = io.github.enricof64.eri.chat.data.ConversationBus()

    /** The list's source: [backend], with a chat's own space entered around the calls that act on it (SPEC §404). */
    private inner class ListSource : BackendHistorySource(backend) {
        private val inFlight = HashMap<io.github.enricof64.eri.shared.net.ConversationQuery, InFlight>()
        private val offered = HashMap<io.github.enricof64.eri.shared.net.ConversationQuery, Offered>()

        private suspend fun fetch(query: io.github.enricof64.eri.shared.net.ConversationQuery): ConversationListPage = super.conversations(query)

        /**
         * The view model asks for the pinned rows and for the page of one view together; the backend has one list, so ONE call answers
         * both (the pinned rows are cut from it): the second half uses the read that is running, or has just finished, for the first.
         */
        override suspend fun conversations(query: io.github.enricof64.eri.shared.net.ConversationQuery): ConversationListPage = try {
            val key = query.copy(pinned = null, limit = 0)
            val wantPinned = query.pinned == true
            val now = nowSeconds()
            val ready = offered[key]?.takeIf { it.pinned != wantPinned && now - it.at < PAIR_SECONDS }
            val running = inFlight[key]
            val page = when {
                ready != null -> { offered.remove(key); ready.page }
                running != null -> { running.used = true; running.result.await() }
                else -> {
                    val mine = InFlight()
                    inFlight[key] = mine
                    try {
                        fetch(query.copy(pinned = null)).also {
                            mine.result.complete(it)
                            if (!mine.used) offered[key] = Offered(wantPinned, it, now)
                        }
                    } catch (e: Throwable) {
                        mine.result.completeExceptionally(e)
                        throw e
                    } finally {
                        inFlight.remove(key)
                    }
                }
            }
            _listExtra.update { x -> x.copy(netFail = false) }
            if (wantPinned) ConversationListPage(page.results.filter { it.pinned }, page.nextBefore) else page
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            _listExtra.update { x -> x.copy(netFail = isNetwork(e)) }
            throw e
        }

        override suspend fun projects(scope: io.github.enricof64.eri.shared.history.ConversationScope): List<io.github.enricof64.eri.shared.history.HistoryProject> = emptyList()

        override suspend fun <T> acting(id: String, block: suspend () -> T): T = actingInSpace(id, block)
    }

    /**
     * Runs a call that acts on chat [id] of the list with that chat's own space entered (SPEC §404); the space that was active before
     * again after (the person's own one from the list; a work chat that is open keeps its space when its seen mark goes out, SPEC §16.10).
     */
    private suspend fun <T> actingInSpace(id: String, block: suspend () -> T): T {
        val sp = backend.spaces ?: return block()
        // the row may already be gone from the list (an archive removes it at once, before the call goes out): its space was noted when it was read
        val space = if (id in spaceOfRow) spaceOfRow[id] else history.state.value.let { h -> (h.pinned + h.items).firstOrNull { it.id == id } }
            ?.let { io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(it) } ?: return block()
        val before = sp.active()
        sp.enter(space)
        try { return block() } finally { runCatching { sp.enter(before) } }
    }

    /** The work space (null = the person's own) of each chat row the real list has read, by chat id. */
    private val spaceOfRow = HashMap<String, String?>()

    /**
     * The list's source on the real server (SPEC 710 B1): the same [io.github.enricof64.eri.chat.data.ApiHistorySource] as Android (category counts,
     * a paging cursor, the pinned rows read on their own, projects, the turn state), with what the iOS list adds around the list call: the
     * person's own space entered first, the cross-space list when there is a work space, the rows iOS cannot open left out, the last read's
     * connection state, and — where the backend does not show the filter row — the chats only.
     */
    private inner class ApiListSource(repository: io.github.enricof64.eri.shared.BrainRepository) : io.github.enricof64.eri.chat.data.ApiHistorySource(repository) {
        override suspend fun conversations(query: io.github.enricof64.eri.shared.net.ConversationQuery): ConversationListPage = try {
            val q = if (backend.supportsFilters) query else query.copy(categories = setOf(io.github.enricof64.eri.shared.history.ChatCategory.CHAT))
            val sp = backend.spaces
            val page = if (sp == null) super.conversations(q) else {
                sp.enter(null)
                val across = io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.acrossSpaces(sp.workSpaces().isNotEmpty(), q.q, BackendHistorySource.viewOf(q))
                val read = super.conversations(if (across) q.copy(everywhere = true) else q)
                ConversationListPage(io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.visible(read.results), read.nextBefore)
            }
            page.results.forEach { spaceOfRow[it.id] = io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(it) }
            _listExtra.update { x -> x.copy(netFail = false) }
            page
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            _listExtra.update { x -> x.copy(netFail = isNetwork(e)) }
            throw e
        }

        /** A move may change the chat's space: the next call on it acts in the new one. */
        override suspend fun patchConversation(id: String, patch: io.github.enricof64.eri.shared.history.ConversationPatch) =
            super.patchConversation(id, patch).also { spaceOfRow[id] = io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(it) }

        override suspend fun <T> acting(id: String, block: suspend () -> T): T = actingInSpace(id, block)
    }

    /** The conversation's source on the real server: the work space entered before a chat of it is created (SPEC §404), the open's connection state. */
    private inner class ApiConvSource(repository: io.github.enricof64.eri.shared.BrainRepository) : io.github.enricof64.eri.chat.data.ApiHistorySource(repository) {
        override suspend fun conversation(id: String, beforeSeq: Int?, limit: Int): ConversationPage = try {
            super.conversation(id, beforeSeq, limit).also { openNetFail.value = false }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            openNetFail.value = isNetwork(e)
            throw e
        }

        override suspend fun createConversation(body: ConversationCreate): HistoryConversation {
            if (backend.spaces != null) backend.spaces?.enter(pendingSpace)
            val created = super.createConversation(body)
            pendingCreate = null
            pendingSpace = null
            return created
        }
    }

    /** The real server's sources (Android's), or the backend's own for the fixture and the tests. */
    private fun listSource(): io.github.enricof64.eri.chat.data.HistorySource = (backend as? RepositoryChatBackend)?.let { ApiListSource(it.repository) } ?: ListSource()
    private fun convSource(): io.github.enricof64.eri.chat.data.HistorySource = (backend as? RepositoryChatBackend)?.let { ApiConvSource(it.repository) } ?: ConvSource()

    /** The conversation's source: [backend], the work space entered before a chat of it is created (SPEC §404). */
    private inner class ConvSource : BackendHistorySource(backend) {
        override suspend fun conversation(id: String, beforeSeq: Int?, limit: Int): ConversationPage = try {
            super.conversation(id, beforeSeq, limit).also { openNetFail.value = false }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            openNetFail.value = isNetwork(e)
            throw e
        }

        override suspend fun createConversation(body: ConversationCreate): HistoryConversation {
            // the chat is created in the space it was started for (a work project's), else in the person's own
            if (backend.spaces != null) backend.spaces?.enter(pendingSpace)
            val created = super.createConversation(body)
            pendingCreate = null
            pendingSpace = null
            return created
        }
    }

    /** The «reason» choice of each chat, remembered in the host's composer prefs (`model TAB choice`, the format the iOS app already wrote). */
    private class PrefsReasoning(private val prefs: io.github.enricof64.eri.chatui.composer.ComposerPrefs) : io.github.enricof64.eri.chat.conversation.ReasoningStore {
        private val off = io.github.enricof64.eri.shared.history.ModelThinking.OFF
        private val on = io.github.enricof64.eri.shared.history.ModelThinking.ON
        private fun put(id: String, chosen: String?) = prefs.set(id, io.github.enricof64.eri.chatui.composer.StoredChoice(prefs.get(id)?.model, chosen))
        override fun get(conversationId: String): Boolean? = prefs.get(conversationId)?.chosen?.let { it != off }
        override fun set(conversationId: String, on: Boolean) {
            put(conversationId, if (on) prefs.get(conversationId)?.chosen?.takeIf { it != off } ?: this.on else off)
        }
        override fun level(conversationId: String): String? = prefs.get(conversationId)?.chosen?.takeIf { it != on && it != off }
        override fun setLevel(conversationId: String, level: String) { put(conversationId, level) }
    }

    /** The model picked for each chat, remembered in the same prefs. */
    private class PrefsModelChoice(private val prefs: io.github.enricof64.eri.chatui.composer.ComposerPrefs) : io.github.enricof64.eri.chat.conversation.ModelChoiceStore {
        override fun get(conversationId: String): String? = prefs.get(conversationId)?.model
        override fun set(conversationId: String, model: String?) =
            prefs.set(conversationId, io.github.enricof64.eri.chatui.composer.StoredChoice(model, prefs.get(conversationId)?.chosen))
    }

    /** The registry's chat models (the usable ones) and what a chat cost, for the view model's selector. */
    private val modelSource = object : io.github.enricof64.eri.chat.conversation.ChatModelSource {
        override suspend fun chatModelList(): io.github.enricof64.eri.shared.history.CodeModelList =
            backend.chatModels().let { it.copy(results = io.github.enricof64.eri.chatui.composer.ComposerRules.usable(it.results)) }
        override suspend fun imageModels() = backend.imageModels()
        override suspend fun paidUsage(conversationId: String) = backend.paidUsage(conversationId)
    }

    /** The conversation's brain: the open chat, its socket, the turn in flight, drafts, attachments, approvals. [state] derives from it. */
    val conv: io.github.enricof64.eri.chat.conversation.ConversationViewModel = io.github.enricof64.eri.chat.conversation.ConversationViewModel(
        source = convSource(),
        cache = offline?.cache ?: io.github.enricof64.eri.chat.data.InMemoryChatCache(),
        bus = bus,
        connect = { h ->
            connSpace = backend.spaces?.active()
            // `cards` only when the screen really draws the email card; `device_tools` only on this connection (it answers a device_action)
            backend.connect(h.copy(cards = listOfNotNull("mail".takeIf { mailCards != null }, "secret".takeIf { secretCards != null }).ifEmpty { null }, deviceTools = deviceTools?.specs.orEmpty()))
        },
        hello = { sid -> hello().copy(sessionId = sid) },
        readAttachment = { f -> tools?.read(f) ?: throw IllegalStateException("cannot read ${f.name}") },
        releaseAttachments = { files -> tools?.release(files) },
        reasoningModel = null,
        texts = io.github.enricof64.eri.chat.conversation.ConversationViewModel.Texts(
            connectionLost = connectionLost, unsupportedDeviceAction = io.github.enricof64.eri.chatui.phone.DeviceActions.UNSUPPORTED, offlineCopy = "",
            errorText = { code -> if (code == MessageRules.ERROR_REPLY_NOT_FOUND && replyNotFound.isNotBlank()) replyNotFound else describeFrame?.invoke(code) }, reconnectFailed = reconnectFailed, interrupted = reconnectFailed,
            replyNotFound = replyNotFound,
        ),
        describe = { e -> describe(e) },
        describeWhat = describeWhat,
        decideApproval = if (backend.supportsApprovals) ({ id, decision, nonce, remember -> backend.decideApproval(id, decision, nonce, remember) }) else null,
        approvalImageSource = if (backend.supportsApprovals) ({ id -> backend.approvalImage(id) ?: throw IllegalStateException("no picture") }) else null,
        decideBatch = if (backend.supportsApprovals) ({ req -> backend.decideBatch(req) }) else null,
        offlineQueue = offline,
        outboxStore = outboxStore,
        chatPrefsStore = chatPrefsStore,
        scope = scope,
        models = if (composerPrefs != null) modelSource else null,
        reasoningStore = composerPrefs?.let { PrefsReasoning(it) } ?: io.github.enricof64.eri.chat.conversation.MemoryReasoningStore(),
        choiceStore = composerPrefs?.let { PrefsModelChoice(it) },
        newTurnId = newTurnId,
        createRequest = { st -> pendingCreate?.let { c -> c.copy(knowledgeFolders = st.newChatFolders.takeIf { it.isNotEmpty() } ?: c.knowledgeFolders) } },
        hostActions = deviceTools?.let { dt ->
            { id, name, args ->
                io.github.enricof64.eri.chatui.phone.DeviceActions.answer(dt, id, name, args,
                    onNotice = { n -> conv._state.update { it.copy(error = n) } })
            }
        },
    )

    /** The list's brain: paging, search, filters, the offline copy, edits. This controller derives [ChatListState] from it. */
    val history: io.github.enricof64.eri.chat.history.HistoryViewModel = io.github.enricof64.eri.chat.history.HistoryViewModel(
        source = listSource(),
        cache = offline?.cache ?: io.github.enricof64.eri.chat.data.InMemoryChatCache(),
        bus = bus,
        describe = { e -> describe(e) },
        searchDebounceMs = SEARCH_DEBOUNCE_MS,
        seenStore = object : io.github.enricof64.eri.chat.history.SeenStore {
            override val baseline: Double get() = seenStore.baseline
            override fun all(): Map<String, Double> = seenStore.all()
            override fun markSeen(id: String, at: Double) = seenStore.markSeen(id, at)
        },
        agentFilterStore = agentFilterStore,
        scope = scope,
        describeLoad = { e -> say(e, io.github.enricof64.eri.shared.net.ChatErrorWhat.LOAD) },
        loadOnInit = false,
        searchOffline = true,
    )

    /** What the chat screens draw: the conversation parts of this controller and the list derived from [history]. */
    val state: StateFlow<ChatScreenState> = DerivedStateFlow(listOf(_state, history.state, _listExtra, conv.state, conv.draft, openNetFail)) {
        val c = conv.state.value
        _state.value.copy(
            list = listState(history.state.value, _listExtra.value), conversation = c, handBack = conv.draft.value,
            openOffline = openNetFail.value && c.error != null && c.messages.isEmpty(),
        )
    }

    /** The filter of the list as the chat screens know it: the segment, and one of the categories the segment has no room for. */
    private fun listState(h: io.github.enricof64.eri.chat.history.HistoryState, x: ListExtra): ChatListState {
        val cat = h.filter.category
        val extra = cat?.takeIf { it in ChatListView.EXTRA_CATEGORIES }
        val segment = when (cat) {
            io.github.enricof64.eri.shared.history.ChatCategory.CHAT -> ChatListFilter.CHAT
            io.github.enricof64.eri.shared.history.ChatCategory.ASSISTANT -> ChatListFilter.VOICE
            io.github.enricof64.eri.shared.history.ChatCategory.CODE -> ChatListFilter.CODE
            else -> ChatListFilter.ALL
        }
        val failed = !h.loading && h.error != null
        return ChatListState(
            items = h.pinned + h.items,
            loading = h.loading && !h.filter.searching,
            loaded = x.loaded,
            error = h.error.takeIf { !h.loading },
            offline = h.offline || (failed && x.netFail),
            query = h.filter.query,
            searching = h.loading && h.filter.searching,
            actionError = x.actionError,
            filter = segment,
            scope = h.filter.scope,
            category = extra,
            agents = h.filter.agents,
            fromCache = h.offline,
        )
    }

    // after every property above exists: a dispatcher that runs at once must find them
    init {
        if (composerEnabled) { conv.loadModels(); conv.loadChatPrefs() }
        // what the conversation view model says as a notice (a branch switch that failed) is the one line above the composer here
        // SPEC §16.10: what is on screen is seen on this device now, and the server's cursor follows (also when it changes while open)
        scope.launch {
            _state.map { s -> s.conversation.conversation?.takeIf { s.open }?.let { it.id to it.updatedAt } }.distinctUntilChanged()
                .collect { p -> if (p != null) markSeen(p.first, p.second) }
        }
        scope.launch { conv.events.collect { e -> if (e is io.github.enricof64.eri.chat.conversation.ConversationEvent.Notice) conv._state.update { it.copy(error = e.text) } } }
        scope.launch { history.state.collect { h -> if (!h.loading && h.error == null && !h.offline) _listExtra.update { x -> if (x.loaded) x else x.copy(loaded = true) } else if (h.offline && !h.loading) _listExtra.update { x -> if (x.loaded) x else x.copy(loaded = true) } } }
        // an edit of the list the server refused: the list is read again as the server has it, and says why
        scope.launch { history.notices.collect { msg -> failedAction(msg) } }
        // what the last read of the list says about the connection (SPEC §392): the queue goes out when it answers, waits when it does not
        offline?.let { o ->
            scope.launch {
                history.state.map { Triple(it.loading, it.offline, it.error) }.distinctUntilChanged().collect { (loading, fromCache, err) ->
                    if (loading) return@collect
                    if (fromCache || (err != null && _listExtra.value.netFail)) o.noteReachable(false)
                    else if (err == null) { o.noteReachable(true); if (o.pending.value.isNotEmpty()) o.flushNow() }
                }
            }
        }
    }

    /** The search field: a blank query shows the whole list again; typing waits a moment so every key is not a request. */
    fun search(query: String) { history.setQuery(query) }

    /** The filter segment: shows that category (voice = the spoken chats too) and reloads. Picking a segment drops the extra category. */
    fun setFilter(filter: ChatListFilter) { history.selectSegment(filter.category, emptySet()) }

    /**
     * SPEC 437: the «Agents» segment: only the chats held with an agent (any agent), as the agent filter set to the whole roster.
     * Like any segment it drops the extra category and shows every kind of chat. Needs the roster; without it nothing changes.
     */
    fun selectAgentsSegment() {
        val ids = io.github.enricof64.eri.shared.history.AgentsSegment.ids(_agents.value)
        if (ids.isEmpty()) return
        history.selectSegment(null, ids)
    }

    /** SPEC 437: a tap on the chip of one agent while «Agents» is lit: that agent alone, tapped again back to every agent. */
    fun tapAgentChip(id: String) {
        val now = history.state.value.filter.agents
        if (now.isEmpty()) return
        setAgents(io.github.enricof64.eri.shared.history.AgentsSegment.tap(now, id, _agents.value))
    }

    /** Whose chats: all, mine or shared with me (SPEC §390). */
    fun setScope(scope: io.github.enricof64.eri.shared.history.ConversationScope) { history.setScope(scope) }

    /** One of the categories the segment has no room for; null = back to the segment's own. Tapping the lit one clears it. */
    fun setCategory(category: io.github.enricof64.eri.shared.history.ChatCategory?) {
        val next = category.takeIf { it != state.value.list.category }
        if (next != null) history.selectSegment(next, emptySet()) else history.setCategory(null)
    }

    /** SPEC §432: flips one agent (or the assistant, [io.github.enricof64.eri.shared.history.AgentFilter.ASSISTANT]) in the filter, keeps it on the device and reloads. */
    fun toggleAgent(id: String) = history.toggleAgent(id)

    /** The whole selection at once; empty clears the filter. */
    fun setAgents(agents: Set<String>) { history.setAgents(agents) }

    // ── «unread» dots (SPEC §390) ──
    /** Last-seen times of the chats; the list reads it to draw the dots. */
    val seen: StateFlow<Map<String, Double>> = DerivedStateFlow(listOf(history.state)) { history.state.value.seen }

    /** [cv] changed after the person last looked at it. */
    fun isUnread(cv: HistoryConversation, seen: Map<String, Double> = this.seen.value): Boolean =
        backend.supportsLibrary && ChatUnread.isUnread(cv, seen, seenStore.baseline, _state.value.conversation.conversation?.id.takeIf { _state.value.open })

    /** Chats not updated after this time count as seen; never reached where the list has no library (no dots). */
    val unreadBaseline: Double get() = if (backend.supportsLibrary) seenStore.baseline else Double.MAX_VALUE

    private fun markSeen(id: String, updatedAt: Double = 0.0) {
        if (!backend.supportsLibrary) return
        history.markSeen(id, maxOf(updatedAt, nowSeconds()))
    }

    /** Whether the list offers the filter segment. */
    val supportsFilters: Boolean get() = backend.supportsFilters

    /**
     * ERI Code sessions open in the Code area, not as a chat: the app that has one sets this (null = every row opens as a chat).
     * Called with the id of the ERI Code session behind the row (`HistoryConversation.code.sessionId`), else the conversation's id.
     */
    var codeHook: ((String) -> Unit)? = null

    /** The ERI Code view model (SPEC 760): a Code conversation opens in the pane with the session's extras; null = no Code here. */
    var codeVm: io.github.enricof64.eri.chat.code.CodeViewModel? = null

    /** A tap on a list row: a Code session goes to the Code area when there is one, anything else opens the chat. */
    fun openRow(cv: HistoryConversation) {
        val code = codeHook
        if (code != null && cv.effectiveCategory == io.github.enricof64.eri.shared.history.ChatCategory.CODE) code(cv.code?.sessionId?.ifBlank { null } ?: cv.id) else open(cv.id)
    }

    fun refreshList() {
        // a work chat is the one acting: the list is not on screen and reading it would take the chat's space away; going back reads it
        if (_state.value.open && backend.spaces?.active() != null) return
        refreshNeedsYou()
        // the person's spaces, asked off the list's path and never while the server is known to be unreachable (SPEC §404.5)
        spaces?.refreshInBackground(reachable = !history.state.value.offline && offline?.reachable?.value != false, now = nowSeconds().toLong() * 1000) { refreshList() }
        history.refresh()
    }

    // ── list actions (SPEC §16.4: pin, rename, archive, delete) ─────────────

    fun pin(cv: HistoryConversation) = edit(cv) { bus.updated(cv.copy(pinned = !cv.pinned)); history.setPinned(cv, !cv.pinned) }

    fun rename(cv: HistoryConversation, title: String) {
        val t = title.trim()
        if (t.isEmpty() || t == cv.title) return
        edit(cv) { bus.updated(cv.copy(title = t)); history.rename(cv, t) }
    }

    /** Archived chats leave the list (they are not shown here). */
    fun archive(cv: HistoryConversation) = edit(cv) { bus.deleted(cv.id); history.setArchived(cv, true) }

    /** The projects a chat can be moved to, or why they could not be read (SPEC §312.6). */
    suspend fun projectChoices(): io.github.enricof64.eri.chatui.more.ProjectChoices = try {
        // every space the person belongs to: a chat can be moved into any project of any of them
        io.github.enricof64.eri.chatui.more.ProjectChoices(runCatching { history.everyProjects() }.getOrDefault(emptyList()).ifEmpty { backend.projects() })
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        io.github.enricof64.eri.chatui.more.ProjectChoices(error = say(e, io.github.enricof64.eri.shared.net.ChatErrorWhat.LOAD))
    }

    /** «Move to project»: [projectId] null = out of any project. Shown at once; a failure puts the list back, with the reason. */
    fun moveToProject(cv: HistoryConversation, projectId: String?) {
        if (projectId == cv.projectId) return
        edit(cv) { bus.updated(cv.copy(projectId = projectId)); history.moveToProject(cv, projectId) }
    }

    /** «Add to project» across spaces: asks first when it changes who can read the chat, then «Moved to … · Undo». */
    val moveFlow: io.github.enricof64.eri.chat.history.ProjectMoveFlow by lazy {
        io.github.enricof64.eri.chat.history.ProjectMoveFlow(
            scope,
            audience = { sid -> backend.spaces?.otherMembers(sid) },
            perform = { cv, pid -> history.moveNow(cv, pid) },
            projectName = { it?.name },
            onError = { history.reportError(it) },
            onMoved = { before, after ->
                val rules = io.github.enricof64.eri.chatui.spaces.ChatSpaceRules
                if (rules.spaceOf(before) != rules.spaceOf(after) && conv.state.value.conversation?.id == after.id)
                    scope.launch { runCatching { backend.spaces?.enter(rules.spaceOf(after)) } }
            },
        )
    }

    /** The list is the offline copy: a change needs the server, so it is refused with the same precise sentence a failed call gives (no row moves, nothing is sent). */
    private fun listOffline(): Boolean {
        if (!history.state.value.offline) return false
        val msg = say(io.github.enricof64.eri.shared.net.BrainApiException(0, "network", "offline"), io.github.enricof64.eri.shared.net.ChatErrorWhat.SAVE)
        _listExtra.update { it.copy(actionError = msg) }
        return true
    }

    fun delete(cv: HistoryConversation) = edit(cv) { bus.deleted(cv.id); history.delete(cv) }

    /** Shows the change at once ([change] puts it on the bus first) and sends it; a failure puts the list back as the server has it, with a short message. */
    private fun edit(cv: HistoryConversation, change: () -> Unit) {
        if (listOffline()) return
        _listExtra.update { it.copy(actionError = null) }
        change()
    }

    private fun failedAction(msg: String) {
        refreshList()
        _listExtra.update { it.copy(actionError = msg) }
    }

    fun dismissActionError() = _listExtra.update { it.copy(actionError = null) }

    // ── conversation (hosted ConversationViewModel) ─────────────────────────

    /** A new, empty chat: nothing is created on the server until the first message. */
    fun newChat() = newChat(null, null, null)

    /** What the first message of a new work chat creates its chat with (the project's folder, private or shared); null = the plain request. */
    private var pendingCreate: ConversationCreate? = null

    /** A new chat in [projectId] and/or with the agent [agentId]; [label] is shown on the empty chat. */
    fun newChat(projectId: String?, agentId: String?, label: String?) = startChat(projectId, agentId, label, null, null)

    /**
     * A new chat in the work project whose chat folder is [folderId], in [spaceId] (SPEC §404.2): shared with the project, or [private]
     * to its author. Nothing is created until the first message; a server that cannot be reached is the caller's to check ([workChatBlocked]).
     */
    fun newWorkChat(spaceId: String, folderId: String, agentId: String?, private: Boolean, label: String?) =
        startChat(folderId, agentId, label, io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.create(folderId, agentId, private), spaceId)

    private fun startChat(projectId: String?, agentId: String?, label: String?, create: ConversationCreate?, space: String?) {
        openJob?.cancel()
        pendingCreate = create
        pendingSpace = space
        drafts.clear()
        if (backend.spaces != null) scope.launch { enterSpace(space) }
        openNetFail.value = false
        conv.newChat(projectId)
        if (agentId != null) conv.selectAgent(agentId)
        _state.update { it.copy(open = true, newIn = label) }
    }

    fun open(id: String) = openChat(id, null, false)

    /** Opens [id], a chat the list does not hold (a project's), in [spaceId] (null = personal): its page request already needs the space. */
    fun openInSpace(id: String, spaceId: String?) = openChat(id, spaceId, true)

    private fun openChat(id: String, space: String?, spaceGiven: Boolean) {
        openJob?.cancel()
        refreshPrefs() // changed on the web meanwhile
        pendingCreate = null
        drafts.clear()
        openNetFail.value = false
        _state.update { it.copy(open = true, newIn = null) }
        val known = state.value.list.items.firstOrNull { it.id == id }
        markSeen(id, known?.updatedAt ?: 0.0)
        // SPEC §404.2: a chat opens in ITS space (the page request itself carries it); an id the list does not know stays where it is
        val target = when { spaceGiven -> space; known != null -> io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(known); else -> backend.spaces?.active() }
        pendingSpace = null
        openJob = scope.launch { if (enterOrFail(target)) conv.open(id, hint = known) }
    }

    /** Loads [id] again (the error screen's «Retry»). */
    fun reload() { conv.reload() }

    /** Back to the list; a turn in flight goes on on the server and is attached again when the chat is reopened. */
    fun back() {
        state.value.conversation.conversation?.id?.let { markSeen(it) }
        openJob?.cancel()
        pendingCreate = null
        pendingSpace = null
        conv.leave()
        _state.update { it.copy(open = false, newIn = null) }
        // the list and its pages are the person's own space again (the connection of a work chat is let go when the next one needs another)
        if (backend.spaces != null) scope.launch { enterSpace(null) }
        refreshList()
    }

    // ── work spaces (SPEC §404) ─────────────────────────────────────────────

    /** Acts in [id]'s space from now on (null = personal). No network for a space the device knows; a failure is reported by the next call. */
    suspend fun enterSpace(id: String?) {
        try { backend.spaces?.enter(id) } catch (e: CancellationException) { throw e } catch (_: Exception) { }
    }

    /** [enterSpace] for opening a chat: if the space cannot be entered the chat is not asked for under the wrong one, and the reason is shown. */
    private suspend fun enterOrFail(id: String?): Boolean {
        val sp = backend.spaces ?: return true
        return try { sp.enter(id); true } catch (e: CancellationException) { throw e } catch (e: Exception) {
            openNetFail.value = isNetwork(e)
            conv._state.update { it.copy(loading = false, error = say(e, io.github.enricof64.eri.shared.net.ChatErrorWhat.OPEN)) }
            false
        }
    }

    /** Runs [block] in the space of the list row [cv] and puts the person's own space back (the list always stands in it). */
    private suspend fun <T> inSpaceOf(cv: HistoryConversation, block: suspend () -> T): T {
        val sp = backend.spaces ?: return block()
        sp.enter(io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(cv))
        try { return block() } finally { runCatching { sp.enter(null) } }
    }

    /** True while a work chat (open, or about to be created) is the one acting: it is never queued and its connection is its own. */
    private fun inWork(): Boolean = backend.spaces?.active() != null || pendingSpace != null

    /**
     * A work chat or a work project needs the server (it is created there, with its folder): while the list is the offline copy or
     * the server did not answer, the person gets the same precise sentence a failed save gives, and nothing is sent (SPEC §404.5).
     * Null = fine to go ahead.
     */
    fun workChatBlocked(): String? {
        val down = history.state.value.offline || offline?.reachable?.value == false
        return if (down) say(io.github.enricof64.eri.shared.net.BrainApiException(0, "network", "offline"), io.github.enricof64.eri.shared.net.ChatErrorWhat.SAVE) else null
    }

    /**
     * «New chat» in [project] of the work space [spaceId], shared with the project or [private]: its chat folder is found or created, then
     * the empty chat opens. Returns the reason in words when it did not start, null when it did.
     */
    suspend fun startWorkChat(spaceId: String, project: io.github.enricof64.eri.shared.spaces.SpaceProject, private: Boolean): String? {
        workChatBlocked()?.let { return it }
        val sp = backend.spaces ?: return null
        return try {
            val folder = sp.folderFor(spaceId, project)
            newWorkChat(spaceId, folder.id, folder.defaultAgentId, private, project.name)
            null
        } catch (e: CancellationException) { throw e } catch (e: Exception) { workChatFailure(e) }
    }

    /**
     * The same «New chat» for a project whose chat folder the list already holds (the one project page): no round trip to find or
     * make the folder, exactly what a plain folder does. Returns the reason in words when it did not start, null when it did.
     */
    fun startChatInFolder(spaceId: String, folder: io.github.enricof64.eri.shared.history.HistoryProject, private: Boolean): String? {
        workChatBlocked()?.let { return it }
        return try {
            newWorkChat(spaceId, folder.id, folder.defaultAgentId, private, folder.name)
            null
        } catch (e: CancellationException) { throw e } catch (e: Exception) { workChatFailure(e) }
    }

    /** A failure of a work chat in words; one that is not an API answer keeps its class and message, so «unexpected error» is traceable. */
    private fun workChatFailure(e: Exception): String {
        val said = say(e, io.github.enricof64.eri.shared.net.ChatErrorWhat.SAVE)
        return if (e is io.github.enricof64.eri.shared.net.BrainApiException) said
        else said + " [" + (e::class.simpleName ?: "error") + (e.message?.takeIf { it.isNotBlank() }?.let { ": " + it.take(80) } ?: "") + "]"
    }

    /** A new project of a work space; returns it, or why it could not be made. */
    suspend fun createWorkProject(spaceId: String, name: String): Pair<io.github.enricof64.eri.shared.spaces.SpaceProject?, String?> {
        workChatBlocked()?.let { return null to it }
        val sp = backend.spaces ?: return null to null
        return try { sp.createProject(spaceId, name.trim()) to null } catch (e: CancellationException) { throw e } catch (e: Exception) { null to say(e, io.github.enricof64.eri.shared.net.ChatErrorWhat.SAVE) }
    }

    /** The composer took the handed-back text. */
    fun handBackConsumed() { active.draftConsumed() }

    /** The chat socket is for the space the chat on screen acts in: another space's socket is let go before this turn. */
    private fun fitSocketToSpace() {
        val sp = backend.spaces ?: return
        if (connSpace != sp.active()) scope.launch { conv.dropConnection() }
    }

    fun send(text: String): Boolean {
        val clean = text.trim()
        val s = active.state.value
        if ((clean.isEmpty() && active._attachments.value.isEmpty()) || ConversationReducer.running(s) || !(s.canSend || canQueue(s)) || s.loading) return false
        // files cannot wait in the queue: say so, keep them in the composer (SPEC §392.3)
        if (offline != null && active._attachments.value.isNotEmpty() && (s.offlineCopy || offline.reachable.value == false || offline.hasWaiting(s.conversation?.id, active.draftKey))) {
            _notices.tryEmit(io.github.enricof64.eri.chatui.composer.AttachmentNotice.OFFLINE)
            return false
        }
        fitSocketToSpace()
        // a paid model answering for the first time in this chat: the view model asks the person first (the text stays in the field)
        return active.send(clean)
    }

    private fun sendTurn(clean: String, askAnswer: io.github.enricof64.eri.shared.history.AskAnswer? = null, withFiles: Boolean = true): Boolean {
        fitSocketToSpace()
        return conv.sendTurn(clean, askAnswer, withFiles)
    }

    /** The person accepted the paid model: the pending message (or regeneration, or second opinion) goes. */
    fun confirmPaid() { fitSocketToSpace(); active.confirmPaid() }

    /** The person said no to the paid-model question. */
    fun dismissPaid() { active.dismissPaid() }

    /** «Condense now» in the context ring: the older turns become a summary; the ring and the divider follow. */
    fun condense() {
        val cid = conv.state.value.conversation?.id ?: return
        if (!composerEnabled || conv.state.value.condensing) return
        _condenseFailure.value = null
        conv._state.update { it.copy(condensing = true) }
        scope.launch {
            try {
                val r = backend.condense(cid)
                conv._state.update { if (it.conversation?.id == cid) ConversationReducer.condensedNow(it, r) else it.copy(condensing = false) }
            } catch (e: CancellationException) {
                conv._state.update { it.copy(condensing = false) }
                throw e
            } catch (e: Exception) {
                conv._state.update { it.copy(condensing = false) }
                _condenseFailure.value = io.github.enricof64.eri.chatui.composer.ComposerRules.condenseFailure((e as? BrainApiException)?.code)
            }
        }
    }

    /** «Regenerate» under the last answer: a new answer as a sibling, then the stored page replaces the bubble. */
    fun regenerate(assistant: io.github.enricof64.eri.chat.conversation.UiMessage) {
        val s = conv.state.value
        if (s.conversation?.id == null) return
        if (ConversationReducer.running(s) || !s.canSend || s.loading) return
        fitSocketToSpace()
        conv.regenerate(assistant)
    }

    // ── the actions under a message: edit, reply, branch switcher (SPEC §381) ──

    /** Edit, reply and the switcher are drawn (ERI Chat on iOS); false = plain bubbles. */
    val messageActions: Boolean get() = backend.supportsMessageActions

    /** «Edit» on a sent question: true = the composer should take its text (the screen does that). */
    fun startEdit(m: UiMessage): Boolean = messageActions && drafts.startEdit(conv.state.value, m)

    /** «Reply» on a message (the button or the swipe): the composer shows its quote. */
    fun startReply(m: UiMessage): Boolean = messageActions && drafts.startReply(conv.state.value, m)

    /** Where the quoted message [id] is in the pages loaded so far: found, in an older page ([ReplyQuote.Where.LoadMore]) or gone. */
    fun locateQuote(id: String): ReplyQuote.Where = ReplyQuote.locate(conv.state.value, id)

    // ── older messages (SPEC §390) ──

    /** The next older page of the open chat (the list scrolled to its top); no-op on a host without message actions. */
    fun loadOlder() { if (messageActions) conv.loadOlder() }

    /**
     * A tap on a quote: loads older pages until the quoted message is on screen. [ReplyQuote.Where.Found] = scroll to it;
     * [ReplyQuote.Where.Missing] = it is on another branch, deleted, or a page failed (the notice line says which).
     */
    suspend fun revealQuote(id: String): ReplyQuote.Where {
        var pages = 0
        while (true) {
            val w = locateQuote(id)
            if (w !is ReplyQuote.Where.LoadMore) return w
            if (!messageActions || pages++ >= MAX_QUOTE_PAGES) return ReplyQuote.Where.Missing
            conv.state.first { !it.loadingOlder }
            val before = conv.state.value.nextBeforeSeq
            if (locateQuote(id) !is ReplyQuote.Where.LoadMore) continue
            if (!loadOlderPage()) return ReplyQuote.Where.Missing
            if (conv.state.value.nextBeforeSeq == before && conv.state.value.hasMore) return ReplyQuote.Where.Missing
        }
    }

    /** True = a page was added. False = nothing to load, one already on the way, or it failed (a notice says so). */
    private suspend fun loadOlderPage(): Boolean {
        val s = conv.state.value
        if (s.conversation?.id == null || !s.hasMore || s.loadingOlder || s.offlineCopy) return false
        val before = s.nextBeforeSeq
        conv.loadOlder()
        val after = conv.state.first { !it.loadingOlder }
        return after.nextBeforeSeq != before || !after.hasMore
    }

    // ── agent picker and «continue as a chat» (SPEC §390) ──

    private val _agents = MutableStateFlow<List<io.github.enricof64.eri.shared.history.ChatAgent>?>(null)
    /** The agents the picker offers; null = not loaded yet. */
    val agents: StateFlow<List<io.github.enricof64.eri.shared.history.ChatAgent>?> = _agents.asStateFlow()

    /** «Continue as a chat» is offered on a read-only assistant chat (ERI Chat on iOS). */
    val supportsPromote: Boolean get() = backend.supportsLibrary

    /** The header offers «switch agent»: ERI Chat on iOS, a backend with a panel, in a chat the person can write in. */
    val supportsAgentPicker: Boolean get() = backend.supportsLibrary && backend.panel != null

    /** Loads the agents for the picker (once; again after a failure). */
    fun loadAgents() {
        if (!supportsAgentPicker || _agents.value != null) return
        scope.launch {
            try { _agents.value = backend.agents(); _agentsFailed.value = false; dropGoneAgents() } catch (e: CancellationException) { throw e } catch (_: Exception) { _agents.value = null; _agentsFailed.value = true }
        }
    }

    /** An agent deleted since (or of another profile on this device) leaves the filter: nothing could be listed under it. */
    private fun dropGoneAgents() {
        val known = _agents.value?.mapTo(HashSet()) { it.id } ?: return
        history.dropGoneAgents(known)
    }

    private val _agentsFailed = MutableStateFlow(false)
    /** The last [loadAgents] failed (the agent filter then says its menu is short). */
    val agentsFailed: StateFlow<Boolean> = _agentsFailed.asStateFlow()

    /**
     * Switches the chat to [agent] (null = the plain assistant). A chat that exists is patched on the server
     * (`PATCH … agent`); a new one only remembers it for its first message.
     */
    fun pickAgent(agent: io.github.enricof64.eri.shared.history.ChatAgent?) {
        val s = conv.state.value
        val cv = s.conversation
        if (cv == null) {
            if (pendingCreate != null || agent != null) pendingCreate = (pendingCreate ?: ConversationCreate()).copy(agentId = AgentPicker.createAgentId(agent))
            conv._state.update { it.copy(newChatAgentId = agent?.id ?: ConversationState.AGENT_NONE) }
            return
        }
        if (agent?.id == cv.agentId || !s.canSend) return
        conv.setAgent(agent?.id)
    }

    /** «Continue as a chat» on a read-only assistant chat: its turns move into a new chat, which opens. */
    fun promote() {
        val s = conv.state.value
        if (s.conversation?.id == null) return
        if (!backend.supportsLibrary || !s.canPromote) return
        val firstUser = s.messages.firstOrNull { it.role == io.github.enricof64.eri.chat.conversation.Role.USER && !it.local }
        val last = s.messages.lastOrNull { !it.local }
        conv.promote(firstUser?.id, last?.id)
    }

    /** Shows the alternative [toId] of a message («‹ 2/3 ›»): its branch becomes the active one. */
    fun switchBranch(toId: String) {
        val s = conv.state.value
        if (s.conversation?.id == null) return
        if (!messageActions || !MessageRules.canSwitchBranch(s)) return
        conv.switchBranch(toId)
        // a draft of a message that is on the other branch goes with it
        scope.launch { conv.state.first { !it.busy }; drafts.prune(conv.state.value.messages) }
    }

    // ── question cards, «Not right», export and second opinion (SPEC 391) ──

    /**
     * Answers a question card (SPEC §22): the next turn, with the structured answer next to the text the server writes for
     * it. Only while the card is the last message and a turn can be sent; attachments are left in the composer.
     */
    fun answerAsk(ask: io.github.enricof64.eri.shared.history.AskRequest, draft: io.github.enricof64.eri.chat.conversation.AskDraft): Boolean {
        val s = conv.state.value
        val m = s.messages.lastOrNull() ?: return false
        if (m.ask?.id != ask.id || !io.github.enricof64.eri.chat.conversation.AskCards.answerable(s, m) || s.loading) return false
        val answer = io.github.enricof64.eri.chat.conversation.AskCards.answer(ask, draft)
        val text = io.github.enricof64.eri.chat.conversation.AskCards.text(answer)
        conv.paidToConfirm()?.let { model -> conv._modelChoice.update { it.copy(confirm = io.github.enricof64.eri.chat.conversation.PaidConfirm(model, text = text, askAnswer = answer)) }; return false }
        return sendTurn(text, answer, withFiles = false)
    }

    /** «Not right» is offered under the answers of a chat the person owns (the host has message actions, the chat is stored). */
    fun canReport(m: UiMessage): Boolean {
        val s = conv.state.value
        return messageActions && !s.offlineCopy && !m.local && !m.streaming && !m.isError && s.conversation != null &&
            io.github.enricof64.eri.shared.history.ChatFeedbacks.canReport(s.conversation, null)
    }

    /** The report on answer [messageId] (null = none yet), or the error text. */
    fun loadFeedback(messageId: String, onResult: (io.github.enricof64.eri.shared.history.ChatFeedback?, String?) -> Unit) { conv.loadFeedback(messageId, onResult) }

    /** «Not right» with an optional one-line note: the server diagnoses the turn in the background. */
    fun sendFeedback(messageId: String, note: String, onResult: (io.github.enricof64.eri.shared.history.ChatFeedback?, String?) -> Unit) {
        conv.sendFeedback(messageId, io.github.enricof64.eri.shared.history.ChatFeedbacks.note(note), onResult)
    }

    /** SPEC §666: a picture just sent from this device (memory only). */
    fun sentPreview(key: String): ByteArray? = conv.sentPreview(key)

    /** SPEC §313: the bytes of a stored attachment for the bubble thumbnail (`thumb`) or the viewer. */
    suspend fun attachmentBytes(id: String, thumb: Boolean): ByteArray = backend.attachmentBytes(id, thumb)

    /** SPEC §313: the signed URL of a stored attachment, to hand to the system (throws when it is gone). */
    suspend fun attachmentUrl(id: String): String = backend.attachmentUrl(id)

    /** The open chat's active branch as Markdown, for the share sheet; null = nothing to share (the reason is then in the notice line). */
    suspend fun exportMarkdown(): String? {
        val c = conv.state.value.conversation ?: return null
        return try {
            backend.exportMarkdown(c.id)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            conv._state.update { it.copy(error = describe(e)) }
            null
        }
    }

    /** The chat can be exported: message actions on, a stored chat with at least one message. */
    val canExport: Boolean get() = messageActions && conv.state.value.let { !it.offlineCopy && it.conversation != null && it.messages.isNotEmpty() && !it.loading }

    /** The API models another opinion can come from: paid and available, and only in a stored chat of a host with message actions. */
    fun secondOpinionModels(): List<io.github.enricof64.eri.shared.history.CodeModelInfo> {
        if (!composerEnabled) return emptyList()
        val s = conv.state.value
        if (!messageActions || s.offlineCopy || s.conversation == null || s.conversation?.readOnly == true || s.messages.isEmpty() || ConversationReducer.running(s)) return emptyList()
        return conv.modelChoice.value.models.filter { it.paid && it.available }
    }

    /**
     * SPEC §193.2: another API model gives an independent opinion on this chat without changing the chat's model; its answer joins
     * the chat labelled with its name. Asks the paid confirmation first (the same dialog as a paid turn).
     */
    fun askSecondOpinion(modelId: String, confirmed: Boolean = false, question: String = "") {
        if (secondOpinionModels().none { it.id == modelId }) return
        conv.askSecondOpinion(modelId, confirmed, question)
    }

    /** The timer cards are drawn (SPEC §400). */
    val timersEnabled: Boolean get() = backend.supportsTimers

    /** «Cancel» on a timer card (SPEC §33.2): the server stops the timer, and the phone drops the notification it scheduled for it. */
    fun cancelTimer(timer: io.github.enricof64.eri.shared.history.ChatTimer) {
        deviceTools?.cancelTimer(timer.id)
        conv.cancelTimer(timer)
    }

    /** The one-line notice above the composer was read. */
    fun dismissError() = active._state.update { it.copy(error = null) }

    /** «Stop»: asks the server to cancel the turn in flight. */
    fun stop() { active.stop() }

    /** «Retry» on a bubble whose connection was lost: the turn is shown as running and attached again. */
    fun retry() { fitSocketToSpace(); conv.retryConnection() }

    /** The app came back to the foreground (or the network did): re-attach a turn left running. */
    fun resume() { conv.onForeground() }

    /**
     * The app came to the front (ERI Chat on iOS): send what waits in the queue, look again at an offline copy, and do what [resume] does.
     * Does nothing on a host without [offline] (ERI Brain's Chat tab).
     */
    fun onForeground() {
        val o = offline ?: return
        o.flushNow()
        if (conv.state.value.offlineCopy) reload()
        if (history.state.value.offline && history.state.value.filter.query.isBlank()) refreshList()
        resume()
    }

    // ── offline (SPEC §392) ──

    /** A new message may be written here although the chat is the offline copy: it waits in the queue. */
    fun canQueue(s: ConversationState): Boolean =
        offline != null && s.offlineCopy && !s.loading && s.conversation?.readOnly != true && !workChat(s) &&
            (s.conversation == null || s.conversation.effectiveCategory in ConversationState.CONTINUABLE)

    /** The chat on screen is a work chat (or a new one for a work project): it is never kept in the offline queue (SPEC §404.5). */
    fun workChat(s: ConversationState): Boolean =
        if (s.conversation != null) io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(s.conversation) != null else pendingSpace != null

    /** Of [all] (the queue), the messages waiting to go in the chat on screen: the open conversation, or the new chat not shown as created yet. */
    fun pendingHere(all: List<io.github.enricof64.eri.chatui.offline.PendingMessage>, s: ConversationState): List<io.github.enricof64.eri.chatui.offline.PendingMessage> =
        all.filter { m -> if (s.conversation != null) m.conversationId == s.conversation.id else m.draftKey != null && m.draftKey == conv.draftKey }

    /** «Cancel» on a waiting message: it leaves the queue and its text goes back to the composer. */
    override fun cancelPending(turnId: String) {
        val text = offline?.cancel(turnId) ?: return
        conv.setDraft(text)
    }

    override fun retryPending(turnId: String) { offline?.retry(turnId) }

    override fun sendPendingNow() { offline?.flushNow() }

    /** A queued message is on the server: its chat shows it (and the answer), the list shows the chat. */
    private fun offlineSettled(conversationId: String, draftKey: String?) {
        val s = conv.state.value
        val here = s.conversation?.id == conversationId || (s.conversation == null && draftKey != null && draftKey == conv.draftKey)
        if (here && !s.busy) {
            if (s.conversation == null) open(conversationId) else reload()
        }
        refreshList()
    }

    /** The server answers again after not answering. */
    private fun backOnline() {
        offline?.flushNow()
        if (conv.state.value.offlineCopy) reload()
        if (history.state.value.offline && history.state.value.filter.query.isBlank()) refreshList()
    }

    /** The chat the pane acts on: the temporary one while it is up (SPEC §713, plan B6), else the person's. The wrappers the pane calls use it. */
    init {
        // SPEC §838: a card the person finished makes one turn that carries only its id; the server writes the note from the card row
        secretCards?.onFinished = { w ->
            scope.launch {
                active.sendSecretCardFollowUp(w.id, org.jetbrains.compose.resources.getString(Res.string.secret_card_sent))
            }
        }
        // files that a share or a draft handed over and the rules left out are reported like a picker's
        conv.onAttachmentReadFailed = { _notices.tryEmit(io.github.enricof64.eri.chatui.composer.AttachmentNotice.FAILED) }
        conv.onAttachmentIssues = { issues ->
            issues.forEach { _notices.tryEmit(if (it == io.github.enricof64.eri.chat.data.AttachmentRules.Issue.TOO_BIG) io.github.enricof64.eri.chatui.composer.AttachmentNotice.TOO_BIG else io.github.enricof64.eri.chatui.composer.AttachmentNotice.TOO_MANY) }
        }
    }

    internal val active: io.github.enricof64.eri.chat.conversation.ConversationViewModel get() = conv.temporaryVm.value ?: conv

    // ── temporary chat (SPEC §713): held by the conversation view model, never saved ──
    /** «Nuova chat temporanea»: ends the one on screen, if any, and opens a new one over the chat. */
    fun startTemporaryChat() = conv.startTemporaryVm()

    fun closeTemporaryChat() = conv.closeTemporaryChat()

    // ── the voice chat as messages of the open chat (SPEC 725) ──
    private var voiceJob: Job? = null

    /**
     * The microphone button: the chat is created now if it is new (the first spoken turn lands in it), and what is said and answered
     * becomes messages of it. A temporary chat takes up its own session (SPEC §713.8); in a work space the voice stays as it was (its socket is the person's own).
     */
    fun startVoice() {
        val hook = voice ?: return
        conv.temporaryVm.value?.let { t ->
            // SPEC §713.8: the temporary chat's voice takes up ITS session; nothing is created or stored
            scope.launch {
                val sid = try { t.voiceTemporarySession() } catch (e: CancellationException) { throw e } catch (e: Exception) { return@launch }
                hook.startTemporary(sid, t::voiceTurnOptions) { st, ev -> attachVoice(st, ev) }
            }
            return
        }
        if (inWork()) { hook.start(_state.value.conversation.conversation?.id); return }
        scope.launch {
            val cid = try {
                conv.voiceChatConversation()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                conv._state.update { it.copy(error = describe(e)) }
                return@launch
            }
            hook.start(cid, conv::voiceTurnOptions, ::attachVoice)
        }
    }

    /** One coroutine feeds the bridge (it needs that): the session's state and its events, in the order they come. */
    fun attachVoice(state: kotlinx.coroutines.flow.Flow<io.github.enricof64.eri.shared.assist.voice.VoiceState>, events: kotlinx.coroutines.flow.Flow<io.github.enricof64.eri.shared.assist.voice.VoiceEvent>?) {
        voiceJob?.cancel()
        val bridge = io.github.enricof64.eri.chat.voice.VoiceChatBridge(active.voiceSink)
        val all = kotlinx.coroutines.flow.merge(
            state.map<io.github.enricof64.eri.shared.assist.voice.VoiceState, Any> { it },
            events?.map<io.github.enricof64.eri.shared.assist.voice.VoiceEvent, Any> { it } ?: kotlinx.coroutines.flow.emptyFlow(),
        )
        voiceJob = scope.launch {
            all.collect { x ->
                when (x) {
                    is io.github.enricof64.eri.shared.assist.voice.VoiceState -> bridge.onState(x)
                    is io.github.enricof64.eri.shared.assist.voice.VoiceEvent -> {
                        bridge.onEvent(x)
                        if (x is io.github.enricof64.eri.shared.assist.voice.VoiceEvent.ApprovalRequested) active.voiceApproval(x.approval)
                    }
                }
            }
        }
    }

    fun close() {
        voiceJob?.cancel()
        voice?.end()
        closeTemporaryChat()
        offline?.close()
        openJob?.cancel()
        dictation?.cancel()
        folderLink.close()
        conv.release()
    }

    // ── deciding (SPEC §26.3, §312) ──

    /** The UI language (`it` / `en`…) the approval cards speak. */
    val language: String get() = hello().lang

    /** This host can approve from here (it has a lock to ask). «Deny» is always available. */
    val canApprove: Boolean get() = approvalGate != null

    fun dismissApprovalNotice() { _approvalNotice.value = null }

    /** The unlock before an approve: true = go on. ONE unlock per call, whatever the number of items. */
    private suspend fun unlocked(title: String): Boolean {
        val g = approvalGate ?: return false
        return when (g.unlock(title)) {
            true -> true
            null -> { _approvalNotice.value = ApprovalNotice.NO_LOCK; false }
            false -> { _approvalNotice.value = ApprovalNotice.UNLOCK_FAILED; false }
        }
    }

    /** One card: «Approve» (after the unlock) or «Deny» (never gated). */
    fun decideApproval(card: io.github.enricof64.eri.shared.model.ApprovalCard, approve: Boolean, unlockTitle: String) {
        if (approve) unlockThen(unlockTitle) { decideCard(card, true) } else decideCard(card, false)
    }

    /** The unlock in front of an «Approve» that the shared cards ask for themselves: [then] runs once the person unlocked; a refusal leaves the notice line. */
    fun unlockThen(unlockTitle: String, then: () -> Unit) {
        scope.launch { if (unlocked(unlockTitle)) then() }
    }

    /** The decision of one card, the unlock already done (or not needed: a deny). [remember] only counts for an approve of a card that offers it. */
    fun decideCard(card: io.github.enricof64.eri.shared.model.ApprovalCard, approve: Boolean, remember: Boolean = false) {
        conv.decideApproval(card.id, approve, remember)
    }

    /** The picture of an approval card (SPEC §157.3); null when there is none or it cannot be loaded. */
    suspend fun approvalImage(id: String): ByteArray? =
        try { backend.approvalImage(id) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (_: Exception) { null }

    fun toggleGroupItem(groupId: String, id: String) = conv.toggleGroupItem(groupId, id)
    fun selectAllGroup(groupId: String, all: Boolean) = conv.selectAllGroup(groupId, all)
    fun dismissGroup(groupId: String) = conv.dismissGroup(groupId)

    /** A group: «Approve selected» (confirmation done by the card; ONE unlock here), «Deny all» or the «Deny» of one row ([only]). */
    fun decideGroup(group: io.github.enricof64.eri.shared.model.ApprovalGroup, approve: Boolean, unlockTitle: String, only: String? = null, ids: Set<String>? = null) {
        if (approve) unlockThen(unlockTitle) { decideGroupNow(group, true, only, ids) } else decideGroupNow(group, false, only, ids)
    }

    /** The decision of a group, the unlock already done (or not needed: a deny). */
    fun decideGroupNow(group: io.github.enricof64.eri.shared.model.ApprovalGroup, approve: Boolean, only: String? = null, ids: Set<String>? = null) {
        conv.decideGroup(group, approve, only, ids)
    }

    private fun isNetwork(e: Throwable): Boolean = if (e is BrainApiException) e.isNetwork else true

    companion object {
        const val CHAT_CLIENT = "chat"
        /** [panelRequest]: open the agents page on the proposals inbox. */
        const val PANEL_PROPOSALS = "agents/proposals"
        /** [panelRequest]: `project:<pr_id>` opens the Projects area on that project (SPEC §809.5). */
        const val PANEL_PROJECT = "project:"
        /** [panelRequest]: `projects:invites:<folder id>` / `projects:open:<folder id>` (SPEC §832); the id may be empty. */
        const val PANEL_PROJECTS = "projects:"
        private val PROJECT_ID = Regex("^pr_[0-9A-HJKMNP-TV-Z]{26}$")
    }
}

/**
 * A [StateFlow] computed from other state flows: [value] is always fresh (no collector has to run for it), and a collector gets a
 * new value whenever one of [sources] changes. For the state a host derives from the view models it hosts.
 */
internal class DerivedStateFlow<T>(private val sources: List<StateFlow<*>>, private val make: () -> T) : StateFlow<T> {
    override val value: T get() = make()
    override val replayCache: List<T> get() = listOf(value)
    override suspend fun collect(collector: kotlinx.coroutines.flow.FlowCollector<T>): Nothing {
        kotlinx.coroutines.flow.combine(sources) { make() }.distinctUntilChanged().collect(collector)
        throw IllegalStateException("a state flow does not complete")
    }
}

/** A read of the list still running, and whether the other half of the pair (pinned rows / page) has used it. */
private class InFlight(val result: kotlinx.coroutines.CompletableDeferred<ConversationListPage> = kotlinx.coroutines.CompletableDeferred(), var used: Boolean = false)

/** A finished read that the other half of the pair has not asked for yet. */
private class Offered(val pinned: Boolean, val page: ConversationListPage, val at: Double)

