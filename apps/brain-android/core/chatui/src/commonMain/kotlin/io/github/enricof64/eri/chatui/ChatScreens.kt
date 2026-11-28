package io.github.enricof64.eri.chatui

import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import kotlinx.coroutines.delay
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Groups
import androidx.compose.material.icons.rounded.SmartToy
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material.icons.rounded.PushPin
import androidx.compose.material3.IconButton
import androidx.compose.ui.text.input.ImeAction
import io.github.enricof64.eri.chatui.resources.chat_search_clear
import io.github.enricof64.eri.chatui.resources.chat_search_empty
import io.github.enricof64.eri.chatui.resources.chat_search_hint
import androidx.compose.animation.AnimatedContent
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.collectAsState
import kotlinx.coroutines.launch
import io.github.enricof64.eri.chat.ui.FeedbackDialog
import io.github.enricof64.eri.chat.ui.MessageActions
import io.github.enricof64.eri.chat.ui.MessageItem
import io.github.enricof64.eri.chat.ui.ReplySwipe
import io.github.enricof64.eri.chat.ui.ReplyChip
import io.github.enricof64.eri.chat.ui.chatOrbLink
import io.github.enricof64.eri.chat.ui.rememberReplyReduceMotion
import io.github.enricof64.eri.chat.conversation.AskCards
import io.github.enricof64.eri.chatui.approval.approvalItems
import io.github.enricof64.eri.chatui.offline.pendingItems
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ReplyQuote
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.components.BrainOutlineIconButton
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.components.ErrorState
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * Builds the [ChatHost] of a chat screen: strings come from the localised resources, the controller lives as
 * long as the composition and closes its socket when it leaves.
 */
@Composable
fun rememberChatHost(
    backend: ChatBackend,
    hello: () -> ClientMessage.Hello,
    voice: ChatVoiceHook? = null,
    /** Where the composer's per-chat model and reasoning choice is kept; null = no model picker, thinking selector, Deep Search or ring. */
    composerPrefs: io.github.enricof64.eri.chatui.composer.ComposerPrefs? = null,
    /** The language of the email card's texts: `it` for Italian, English otherwise. */
    mailLang: String = hello().lang,
    /** The platform's microphone (and pickers) for the composer; null = none. */
    tools: io.github.enricof64.eri.chatui.composer.ComposerTools? = null,
    /** The unlock in front of an approve in the chat (Face ID / passcode on iOS); null = «Deny» only. */
    approvalGate: io.github.enricof64.eri.chatui.code.ApprovalGate? = null,
    /** The offline queue and copy of the active profile (SPEC §392); null = none (ERI Brain's Chat tab). */
    offlineStores: io.github.enricof64.eri.chatui.offline.OfflineStores? = null,
    /** Last-seen times for the list's «unread» dots (the device's storage on iOS); null = kept in memory only. */
    seenStore: ChatSeenStore? = null,
    /** The phone's timer and location for the server's `device_action` (SPEC §400); null = none declared. */
    deviceTools: io.github.enricof64.eri.chatui.phone.ChatDeviceTools? = null,
    /** Where focus mode is remembered (the device's storage on iOS); null = memory only. */
    focusStore: io.github.enricof64.eri.chatui.focus.FocusStore? = null,
    /** Where the list's agent filter is remembered (SPEC §432; the device's storage on iOS); null = memory only. */
    agentFilterStore: io.github.enricof64.eri.shared.history.AgentFilterStore? = null,
): ChatHost {
    val scope = rememberCoroutineScope()
    val errs = rememberChatErrorTexts()
    val lost = stringResource(Res.string.chat_connection_lost)
    val failed = stringResource(Res.string.chat_reconnect_failed)
    val replyNotFound = stringResource(Res.string.chat_reply_not_found)
    val controller = remember(backend) {
        ChatHost(
            backend = backend,
            scope = scope,
            hello = hello,
            // Never the exception's own text (English, technical, sometimes the server's): a short localised sentence by kind.
            describe = { e -> errs.text(e) },
            describeWhat = { e, at -> errs.text(e, at) },
            describeFrame = { code -> errs.frame(code) },
            connectionLost = lost,
            reconnectFailed = failed,
            replyNotFound = replyNotFound,
            seenStore = seenStore ?: MemoryChatSeenStore(),
            focusStore = focusStore,
            agentFilterStore = agentFilterStore ?: io.github.enricof64.eri.shared.history.MemoryAgentFilterStore(),
            voice = voice,
            composerPrefs = composerPrefs,
            tools = tools,
            approvalGate = approvalGate,
            deviceTools = deviceTools,
            // SPEC §714: with the device's storage the outbox and the «show thinking» choice survive the app being killed; own keys,
            // shared with nothing else (the temporary chat never gets them)
            outboxStore = offlineStores?.let { o -> io.github.enricof64.eri.chat.data.KvOutboxStore(o.kv, o.profileId) }
                ?: io.github.enricof64.eri.chat.conversation.MemoryOutboxStore(),
            chatPrefsStore = offlineStores?.let { o -> io.github.enricof64.eri.chat.data.KvChatPrefsStore(o.kv, o.profileId) }
                ?: io.github.enricof64.eri.chat.conversation.MemoryChatPrefsStore(),
            offline = offlineStores?.let { o ->
                io.github.enricof64.eri.chatui.offline.OfflineModel(backend, io.github.enricof64.eri.chatui.offline.PendingStore(o.kv, o.profileId), o.cache, scope, hello)
            },
            mailCards = io.github.enricof64.eri.chatui.mailcard.MailCardRegistry(
                api = { backend.mailCards() },
                now = { kotlin.time.Clock.System.now().toEpochMilliseconds() },
                strings = io.github.enricof64.eri.chatui.mailcard.MailCardStrings.forLanguage(mailLang),
            ),
        )
    }
    DisposableEffect(controller) { onDispose { controller.close() } }
    return controller
}

/** Which short, localised sentence a failure gets. Pure, so it is tested without the resources. */
object ChatErrors {
    fun describe(e: Throwable, auth: String, offline: String, server: String, generic: String): String {
        val api = e as? BrainApiException ?: return generic
        return when {
            api.isAuth -> auth
            api.isNetwork -> offline
            api.status >= 500 -> server
            else -> generic
        }
    }
}

/** ERI Chat: the list of chats, and a conversation over it. The one screen Android and iOS share. */
@Composable
fun ChatRoot(
    controller: ChatHost,
    modifier: Modifier = Modifier,
    panel: ChatPanelHost? = null,
    /** What the platform adds to the Settings page (the account card); only used when the backend has the list menu. */
    settings: io.github.enricof64.eri.chatui.more.ChatSettingsHost? = null,
    /** DEBUG SEAM: open this page of the list menu at start. */
    startPage: io.github.enricof64.eri.chatui.more.ChatPage? = null,
    sharedPane: Boolean = ChatPaneSeam.shared,
) {
    val state by controller.state.collectAsState()
    val temporary by controller.temporary.collectAsState()
    var page by remember { mutableStateOf(startPage.takeIf { controller.more != null }) }
    LaunchedEffect(controller) { controller.refreshList() }
    // SPEC §392: back in front = send what waits, look again at an offline copy (only where the host has the offline queue)
    val front = io.github.enricof64.eri.chatui.code.rememberAppInFront()
    var wasFront by remember { mutableStateOf(front) }
    LaunchedEffect(front) { if (front && !wasFront) controller.onForeground(); wasFront = front }
    androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.chatui.mailcard.LocalMailCards provides controller.mailCards) {
        Surface(modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
            Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
                // SPEC §713: a temporary chat takes the whole screen; nothing under it is touched
                val temp = temporary
                if (temp != null) io.github.enricof64.eri.chat.temporary.TemporaryChatScreen(
                    temp, assistantName = stringResource(Res.string.chat_reply_assistant),
                    onClose = controller::closeTemporaryChat, newChat = controller::startTemporaryChat)
                else AnimatedContent(targetState = state.open, label = "chat-screen") { open ->
                    when {
                        open && sharedPane -> ChatPane(controller)
                        open -> ConversationScreen(controller, state)
                        panel != null && panel.pageOpen -> panel.Page()
                        page != null -> io.github.enricof64.eri.chatui.more.ChatMorePage(page!!, controller, settings, onClose = { page = null })
                        else -> ChatListScreen(controller, state.list, panel, onPage = { page = it })
                    }
                }
            }
        }
    }
}

// ── conversation ─────────────────────────────────────────────────────────────

@Composable
fun ConversationScreen(controller: ChatHost, screen: ChatScreenState) {
    val s = screen.conversation
    val c = BrainTheme.colors
    ReadAloudStopOnLeave()
    // a tap on a quote that could not be found even after paging back (another branch, or removed)
    var notShown by remember { mutableStateOf(false) }
    LaunchedEffect(notShown) { if (notShown) { delay(6000); notShown = false } }
    val waiting = controller.pendingHere(controller.offlinePending.collectAsState().value, s)
    // SPEC §404.4: focus mode keeps only the conversation and the message field (and the way back and out)
    val focusOn = controller.focus?.on?.collectAsState()?.value == true
    Column(Modifier.fillMaxSize()) {
        if (focusOn) io.github.enricof64.eri.chatui.focus.FocusBar(controller, onBack = controller::back)
        else ConversationHeader(s, onBack = controller::back, subtitle = { ConversationSubtitle(controller, s) }, trailing = {
            io.github.enricof64.eri.chatui.extras.ExportChatButton(controller, s)
            io.github.enricof64.eri.chatui.focus.FocusToggleButton(controller)
            // SPEC §713: the legacy iOS header has no ⋮; this one holds the single entry (the shared pane has the entry in its own ⋮)
            TemporaryChatMenu(onTemporaryChat = controller::startTemporaryChat)
        })
        if (s.offlineCopy && controller.offline != null) io.github.enricof64.eri.chatui.offline.OfflineBanner(stringResource(Res.string.offline_banner_chat))
        if (!focusOn && s.conversation == null && screen.newIn != null) Text(
            screen.newIn, style = BrainType.meta, color = c.t3,
            modifier = Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs),
        )
        Box(Modifier.weight(1f).fillMaxWidth()) {
            when {
                s.error != null && s.messages.isEmpty() -> ErrorState(
                    title = stringResource(if (screen.openOffline) Res.string.chat_offline_title else Res.string.chat_error_title),
                    message = s.error?.takeIf { it.isNotBlank() } ?: stringResource(Res.string.chat_offline_body),
                    actionLabel = stringResource(Res.string.chat_retry),
                    onAction = controller::reload,
                    modifier = Modifier.padding(top = Space.xxl),
                )
                s.loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { EriOrb(size = 96.dp, mode = OrbMode.THINKING) }
                s.messages.isEmpty() && waiting.isEmpty() -> Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
                    EriOrb(size = 200.dp, style = OrbStyle.Hero)
                    Spacer(Modifier.height(Space.lg))
                    Text(stringResource(Res.string.chat_greeting), style = BrainType.display, color = c.t1)
                }
                else -> MessageList(controller, s, waiting) { notShown = true }
            }
        }
        // a failure with messages on screen (a branch switch, a regenerate) has no error page: one line above the composer
        s.error?.takeIf { it.isNotBlank() && s.messages.isNotEmpty() }?.let { NoticeLine(it, onDismiss = controller::dismissError) }
        if (notShown) NoticeLine(stringResource(Res.string.chat_reply_not_shown), onDismiss = { notShown = false })
        io.github.enricof64.eri.chatui.approval.ApprovalNoticeLine(controller, remember { io.github.enricof64.eri.chatui.approval.ApprovalStrings.forLanguage(controller.language) })
        ReadOnlyBar(controller, s)
        io.github.enricof64.eri.chatui.composer.ComposerHost(controller, s, screen.handBack)
    }
}

@Composable
private fun ConversationHeader(s: ConversationState, onBack: () -> Unit, subtitle: @Composable () -> Unit = {}, trailing: @Composable () -> Unit = {}) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
        BrainOutlineIconButton(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.chat_back), onClick = onBack)
        Spacer(Modifier.size(Space.md))
        Column(Modifier.weight(1f)) {
            Text(
                s.conversation?.title?.ifBlank { null } ?: stringResource(Res.string.chat_untitled),
                style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
            subtitle()
        }
        trailing()
        // ERI's orb: thinking while a turn runs, idle otherwise
        EriOrb(size = 36.dp, mode = if (ConversationReducer.running(s)) OrbMode.THINKING else OrbMode.IDLE, style = OrbStyle.TopBar)
    }
}

@Composable
private fun MessageList(controller: ChatHost, s: ConversationState, waiting: List<io.github.enricof64.eri.chatui.offline.PendingMessage>, onNotShown: () -> Unit) {
    val errs = rememberChatErrorTexts()
    val labels = ChatMarkdownLabels(
        copyCode = stringResource(Res.string.chat_copy_code),
        copied = stringResource(Res.string.chat_copied),
        code = stringResource(Res.string.chat_code),
    )
    // newest at the bottom: a reversed list stays anchored there while the last answer grows
    // SPEC §312: the approval cards sit under the newest message (first in a reversed list); none on a backend without them
    val approvals by controller.approvals.collectAsState()
    // SPEC §393: the note for the model that repeats an approval's outcome is not drawn (its card shows it)
    val shown = remember(s.messages, approvals.cards) { io.github.enricof64.eri.chat.conversation.ApprovalNotes.visible(s.messages, approvals.cards) }
    val rows = remember(shown) { shown.asReversed() }
    val approvalNow by io.github.enricof64.eri.chatui.approval.rememberApprovalNow(approvals.cards.isNotEmpty())
    val approvalRows = remember(approvals, approvalNow) { approvals.rows(approvalNow).asReversed() }
    val animations by controller.animations.collectAsState()
    val listState = androidx.compose.foundation.lazy.rememberLazyListState()
    var highlightId by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    // SPEC §381: edit, reply and the branch switcher; none on a host without them (ERI Brain's Chat tab keeps copy, share, regenerate)
    val full = controller.messageActions
    val c = BrainTheme.colors
    val clipboard = LocalClipboardManager.current
    val share = rememberShareText()
    val readAloud = rememberReadAloud()
    val reading = readAloud?.playing?.collectAsState()?.value
    val uri = androidx.compose.ui.platform.LocalUriHandler.current
    val sourceOpener = io.github.enricof64.eri.chatui.sources.LocalSourceOpener.current
    val artifacts = io.github.enricof64.eri.chatui.artifacts.LocalArtifactCards.current
    val openArtifactId = artifacts?.viewer?.state?.collectAsState()?.value?.ref?.id
    val speaker = stringResource(Res.string.chat_reply_assistant)
    val stillAnswering = stringResource(Res.string.still_answering, speaker)
    val copiedText = stringResource(Res.string.chat_copied)
    val attachmentGone = stringResource(Res.string.attachment_gone)
    var feedbackFor by remember { mutableStateOf<String?>(null) }
    // one line over the list: «Copied», or what the feedback dialog says (iOS has no toast)
    var flash by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(flash) { if (flash != null) { delay(2200); flash = null } }
    val reduceMotion = rememberReplyReduceMotion(animations)
    // SPEC §390: a tap on a quote → the older page is read in first, then the list scrolls to it
    val openQuote: ((String) -> Unit)? = if (full) { id: String ->
        scope.launch {
            when (val w = controller.revealQuote(id)) {
                is io.github.enricof64.eri.chat.conversation.ReplyQuote.Where.Found -> {
                    // the list is reversed and the approval cards come first; read the messages again, paging may have added some
                    val all = controller.state.value.conversation.messages
                    val vis = io.github.enricof64.eri.chat.conversation.ApprovalNotes.visible(all, approvals.cards)
                    val at = io.github.enricof64.eri.chat.conversation.ApprovalNotes.shiftedIndex(all, vis, w.index)
                    listState.animateScrollToItem(waiting.size + approvalRows.size + (vis.size - 1 - at))
                    highlightId = id; delay(HIGHLIGHT_MS); if (highlightId == id) highlightId = null
                }
                else -> onNotShown()
            }
        }
    } else null
    val canCancelTimer = controller.timersEnabled && s.conversation?.readOnly != true && !s.offlineCopy
    val lastId = s.messages.lastOrNull()?.id
    val busy = ConversationReducer.running(s)
    // what a row may do; the shared `MessageItem` draws only the actions that are not null
    val attachmentImages = remember(controller) { io.github.enricof64.eri.chat.ui.AttachmentImageLoader { id, thumb -> controller.attachmentBytes(id, thumb) } }
    fun actionsFor(m: UiMessage): MessageActions = MessageActions(
        onCopy = { x: UiMessage -> clipboard.setText(AnnotatedString(x.text)); flash = copiedText },
        // SPEC §313: a signed link, opened by the system; «no longer available» when it fails
        imageLoader = if (!s.offlineCopy) attachmentImages else null,
        onOpenAttachment = if (!s.offlineCopy) { a: io.github.enricof64.eri.shared.history.HistoryAttachment ->
            scope.launch {
                io.github.enricof64.eri.chat.conversation.openStoredAttachment(a, link = { controller.attachmentUrl(it) },
                    open = { uri.openUri(it) }, unavailable = { flash = attachmentGone })
            }
        } else null,
        onShare = { x: UiMessage -> share(x.text) },
        onEdit = if (full && io.github.enricof64.eri.chat.conversation.MessageRules.canEdit(s, m)) { x: UiMessage -> controller.startEdit(x) } else null,
        // «Regenerate» only under the newest answer of a chat the person can write in
        onRegenerate = if (m.id == lastId && s.canSend && !busy && !m.local) { x: UiMessage -> controller.regenerate(x) } else null,
        onReadAloud = readAloud?.let { r -> { x: UiMessage -> r.toggle(x.id, x.text) } },
        onSwitchBranch = if (full && io.github.enricof64.eri.chat.conversation.MessageRules.showsSwitcher(s, m)) { id: String -> controller.switchBranch(id) } else null,
        onPromote = null,
        onOpenArtifact = artifacts?.let { host -> { ref: io.github.enricof64.eri.shared.history.ArtifactRef -> host.open(ref) } },
        openArtifactId = openArtifactId,
        inlineCards = artifacts?.inlineCards,
        onReconnect = { _: UiMessage -> controller.retry() },
        onCancelTimer = if (canCancelTimer) { t: io.github.enricof64.eri.shared.history.ChatTimer -> controller.cancelTimer(t) } else null,
        // SPEC §37, §400: a Brain document opens in the app's own sheet where the host has one, a web page in the browser
        onSource = { src: io.github.enricof64.eri.shared.history.ChatSource ->
            if (sourceOpener != null && io.github.enricof64.eri.chat.conversation.ChatSources.action(src) is io.github.enricof64.eri.chat.conversation.SourceAction.OpenDocument) sourceOpener.open(src)
            else sourceUrl(src)?.let { u -> runCatching { uri.openUri(u) } }
        },
        animations = animations,
        onFeedback = if (full && controller.canReport(m)) { x: UiMessage -> feedbackFor = x.id } else null,
        onReply = if (full) { x: UiMessage -> controller.startReply(x) } else null,
        readingId = reading,
    )
    androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.chatui.approval.LocalChatAnimations provides animations) {
    Box(Modifier.fillMaxSize()) {
    LazyColumn(Modifier.fillMaxSize(), state = listState, reverseLayout = true, contentPadding = androidx.compose.foundation.layout.PaddingValues(vertical = Space.md)) {
        pendingItems(waiting, errs, controller)
        approvalItems(approvals, approvalRows, controller)
        items(rows, key = { it.listKey }) { m ->
            // the next message in time (the list is reversed): the reply that followed a question card
            val next = if (m.ask != null) s.messages.indexOfFirst { it.id == m.id }.let { i -> if (i >= 0) s.messages.getOrNull(i + 1) else null } else null
            val replyOk = full && ReplyQuote.canReply(s, m, editing = controller.drafts.editing.value != null)
            val flashBg by androidx.compose.animation.animateColorAsState(
                if (highlightId == m.id) c.s3 else androidx.compose.ui.graphics.Color.Transparent,
                if (reduceMotion) androidx.compose.animation.core.snap() else androidx.compose.animation.core.tween(250), label = "reply-flash")
            Box(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.sm), contentAlignment = Alignment.TopCenter) {
                Box(Modifier.widthIn(max = 820.dp)) {
                    ReplySwipe(enabled = replyOk, reduceMotion = reduceMotion, onReply = { controller.startReply(m) },
                        modifier = Modifier.clip(RoundedCornerShape(14.dp)).background(flashBg)) {
                        MessageItem(
                            m = m,
                            assistantName = speaker,
                            isLastAssistant = m.id == lastId,
                            actions = actionsFor(m),
                            status = when { !m.streaming -> null; s.reattaching -> stillAnswering; else -> s.status },
                            markdownLabels = labels,
                            reasoningModel = null,
                            orbLink = chatOrbLink(s, online = true),
                            askAnswerable = m.ask != null && AskCards.answerable(s, m) && !s.loading,
                            onAnswerAsk = { d -> m.ask?.let { controller.answerAsk(it, d) } },
                            askAnswer = next?.takeIf { it.role == Role.USER }?.text,
                            statusFresh = s.statusFresh || s.reattaching,
                            turnStartedAt = s.turnStartedAt,
                            replyable = replyOk,
                            onOpenQuote = openQuote,
                        )
                    }
                }
            }
        }
        // SPEC §390: the top of the loaded part; older pages come in as it scrolls into view (hosts with message actions only)
        if (controller.messageActions && s.hasMore && !s.offlineCopy) item("older") { OlderMessagesRow(s.loadingOlder, s.nextBeforeSeq, onLoad = controller::loadOlder) }
    }
    flash?.let { t ->
        Text(t, style = BrainType.meta, color = c.t1,
            modifier = Modifier.align(Alignment.BottomCenter).padding(bottom = Space.sm).clip(CircleShape).background(c.s3).padding(horizontal = 14.dp, vertical = 8.dp))
    }
    feedbackFor?.let { mid ->
        FeedbackDialog(load = { done -> controller.loadFeedback(mid, done) }, send = { note, done -> controller.sendFeedback(mid, note, done) },
            onNotice = { flash = it }, onDismiss = { feedbackFor = null })
    }
    }
    }
}

/** Only an http(s) address is ever opened from a source chip. */
private fun sourceUrl(s: io.github.enricof64.eri.shared.history.ChatSource): String? =
    listOfNotNull(s.url, s.link).firstOrNull { it.startsWith("https://") || it.startsWith("http://") }

/** Shown instead of the chat when there is no profile yet (the onboarding screen replaces this). */
@Composable
fun NoProfileScreen(modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Surface(modifier.fillMaxSize(), color = c.bg) {
        Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
            EriOrb(size = 160.dp, style = OrbStyle.Hero)
            Spacer(Modifier.height(Space.lg))
            Text(stringResource(Res.string.chat_no_profile_title), style = BrainType.cardTitle, color = c.t1)
            Spacer(Modifier.height(Space.xs))
            Text(stringResource(Res.string.chat_no_profile_body), style = BrainType.bodySmall, color = c.t3)
        }
    }
}

/** A ⋮ with one entry, «Nuova chat temporanea» (SPEC §713), for the iOS conversation header that has no menu of its own. */
@Composable
private fun TemporaryChatMenu(onTemporaryChat: () -> Unit) {
    var open by remember { mutableStateOf(false) }
    androidx.compose.foundation.layout.Box {
        io.github.enricof64.eri.chat.ui.ChatIconButton(
            androidx.compose.material.icons.Icons.Rounded.MoreVert, stringResource(io.github.enricof64.eri.chatui.resources.Res.string.temp_chat_menu), { open = true })
        androidx.compose.material3.DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            androidx.compose.material3.DropdownMenuItem(
                text = { androidx.compose.material3.Text(stringResource(io.github.enricof64.eri.chatui.resources.Res.string.temp_chat_menu)) },
                leadingIcon = { androidx.compose.material3.Icon(androidx.compose.material.icons.Icons.Rounded.VisibilityOff, null) },
                onClick = { open = false; onTemporaryChat() })
        }
    }
}
