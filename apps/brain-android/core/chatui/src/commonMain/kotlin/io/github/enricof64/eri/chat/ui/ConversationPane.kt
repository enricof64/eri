// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import io.github.enricof64.eri.chat.UniqueKeys
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.snap
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.ui.draw.clip
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.DragInteraction
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import io.github.enricof64.eri.ui.components.brainAnimateItem
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.DriveFileMove
import androidx.compose.material.icons.rounded.Archive
import androidx.compose.material.icons.rounded.CreateNewFolder
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Groups
import androidx.compose.material.icons.rounded.IosShare
import androidx.compose.material.icons.rounded.KeyboardArrowDown
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Menu
import androidx.compose.material.icons.rounded.CloseFullscreen
import androidx.compose.material.icons.automirrored.rounded.MenuOpen
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material.icons.rounded.PushPin
import androidx.compose.material.icons.rounded.Unarchive
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.contentDescription
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.components.EriHero
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.chat.agents.AgentLook
import androidx.compose.foundation.border
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * What a host adds to the chat view that the pane has no field for (ERI Chat on iOS: its offline banner, the queue of messages
 * waiting to send, the error line above the composer). Every slot is optional; null = the pane as on Android. Unlike
 * [ConversationExtras] (ERI Code's, which changes how the pane behaves) these only add things.
 */
class ConversationSlots(
    /** Under the top bar and the chat's folders: a banner (offline, a notice). */
    val banner: (@Composable () -> Unit)? = null,
    /** Items after the messages and the approval cards (the messages waiting to send). */
    val listTail: (androidx.compose.foundation.lazy.LazyListScope.() -> Unit)? = null,
    /** [listTail] draws something: the list is shown (and not the empty chat) even with no message yet. */
    val tailVisible: Boolean = false,
    /** Between the messages and the composer (the one line a failure leaves). */
    val aboveComposer: (@Composable () -> Unit)? = null,
    /** Focus mode (SPEC §404.4): the top bar and the chat's folders are left out; the host's banner carries the way back. */
    val focusMode: Boolean = false,
    /** SPEC §713: a temporary chat: nothing of this screen goes to the state the system saves (scroll position, composer text). */
    val temporary: Boolean = false,
)

/** Everything the conversation pane shows, and what it can ask for. */
class ConversationPaneModel(
    val state: ConversationState,
    val attachments: List<PendingAttachment>,
    val editing: UiMessage?,
    val reasoning: Boolean,
    val reasoningModel: String?,
    val assistantName: String,
    val online: Boolean,
    val project: HistoryProject?,
    /** SPEC §13.1: where each attached file is in its early read (a chip without an entry counts as ready). */
    val attachmentLoads: Map<String, io.github.enricof64.eri.chat.data.AttachmentLoad> = emptyMap(),
    /** Agents of the picker (SPEC §17) and the one of this conversation / new chat. */
    val agents: List<ChatAgent> = emptyList(),
    val agent: ChatAgent? = null,
    /** Composer text handed over by another app (ERI Note), not sent yet. */
    val draft: String? = null,
    /** Folders this chat works with: its project's and its own (SPEC §21.11). */
    val folders: List<io.github.enricof64.eri.shared.history.ChatFolder> = emptyList(),
    /** The composer's model selector and the paid-model confirmation (P3). */
    val modelChoice: io.github.enricof64.eri.chat.conversation.ModelChoiceState = io.github.enricof64.eri.chat.conversation.ModelChoiceState(),
    /** Approval cards asked from this conversation (SPEC §26.3). */
    val approvals: io.github.enricof64.eri.chat.conversation.InlineApprovalsUi = io.github.enricof64.eri.chat.conversation.InlineApprovalsUi(),
    /** SPEC §915: the chat boards of this conversation (the latest snapshot of each). */
    val boards: io.github.enricof64.eri.chat.conversation.BoardUi = io.github.enricof64.eri.chat.conversation.BoardUi(),
    /** The composer's «Deep Search» toggle (SPEC §29.1): the next message is a deep research. */
    val deepSearch: Boolean = false,
    /** The composer's «Generate image» mode (SPEC §712): what the server offers and whether it is on. */
    val imageMode: io.github.enricof64.eri.chat.conversation.ImageModeUi = io.github.enricof64.eri.chat.conversation.ImageModeUi(),
    /** The in-chat voice mode, while it runs (its bar replaces the composer); null = none. */
    val voiceChat: io.github.enricof64.eri.chat.voice.VoiceChatUiState? = null,
    /** The empty composer's button can start a voice chat now. */
    val voiceChatOffered: Boolean = false,
    /** «Mostra il ragionamento» (SPEC §37.3), the user's preference. */
    val showThinking: Boolean = true,
    /** The user's display name (profile / `/v1/me`): its first word greets in the empty chat; null = no name. */
    val userDisplayName: String? = null,
    /** The empty chat's time of day; null = now (the debug gallery pins it for screenshots). */
    val timeOfDay: io.github.enricof64.eri.ui.theme.TimeOfDay? = null,
    /** The active work space (SPEC §56): its dot and name lead the subtitle; null = personal (as before). */
    val space: io.github.enricof64.eri.ui.components.SpaceOption? = null,
    /** ERI Code's additions (SPEC §91): the same view, with Code's extras plugged in; null = a plain chat. */
    val extras: ConversationExtras? = null,
    /** Thinking UI state: whether the chip is shown, locked, and available levels. */
    val thinking: io.github.enricof64.eri.chat.conversation.ThinkingUi = io.github.enricof64.eri.chat.conversation.ThinkingUi(),
    /** SPEC §350: the quote the composer's chip shows (the next turn answers it); null = none. */
    val reply: io.github.enricof64.eri.shared.history.ReplyRef? = null,
    /** SPEC §350.3: the message flashing after a tap on its quote. */
    val highlightId: String? = null,
    /** What the host adds to the view (ERI Chat on iOS); null = nothing. */
    val slots: ConversationSlots? = null,
    /** The composer's «Deep Search» chip is offered (false: a host with no composer controls, ERI Brain's chat tab on iOS). */
    val deepSearchOffered: Boolean = true,
    /**
     * The host keeps a message written without a connection and sends it when the server answers (SPEC §767: ERI Chat on Android, as on iOS):
     * Send is not refused while [online] is false, and the banner promises what the queue does. False = as before.
     */
    val queuesOffline: Boolean = false,
) {
    /** Who answers: the agent's name, else the assistant's. */
    val speaker: String get() = agent?.name?.ifBlank { null } ?: assistantName
}

/**
 * What ERI Code plugs into the chat view (SPEC §91): ONE conversation view,
 * the chat's, with these slots filled. Every slot is optional; null = the
 * chat's own behaviour.
 */
class ConversationExtras(
    /** Under the top bar: mode, access level, project · model, the «Modifiche» toggle. */
    val header: (@Composable () -> Unit)? = null,
    /** Items before the messages (QuERI's banner). */
    val listHead: (androidx.compose.foundation.lazy.LazyListScope.() -> Unit)? = null,
    /** Items after the messages (approvals, the end of a session, errors). */
    val listTail: (androidx.compose.foundation.lazy.LazyListScope.() -> Unit)? = null,
    /** Under an answer, after its text (how a turn ended). */
    val messageFooter: (@Composable (UiMessage) -> Unit)? = null,
    /** Between the messages and the composer (the live status line, the terminal). */
    val aboveComposer: (@Composable () -> Unit)? = null,
    /** Turns can be sent (the composer is shown); false = [closedBar]. */
    val canSend: Boolean = true,
    /** Shown instead of the composer when [canSend] is false. */
    val closedBar: (@Composable () -> Unit)? = null,
    /** Chips at the start of the composer's row (the permission mode). */
    val composerChips: (@Composable () -> Unit)? = null,
    /** The composer's placeholder; null = «Chiedi a …». */
    val composerHint: String? = null,
    /** A message can be sent while an answer runs (it steers the agent); the button is «stop» only with an empty field. */
    val sendWhileBusy: Boolean = false,
    /** The composer's ring; null = none. */
    val contextRing: (@Composable () -> Unit)? = null,
    /** Replaces the messages (the «Modifiche» / «Piano» panel on a phone); null = the messages. */
    val panel: (@Composable (Modifier) -> Unit)? = null,
    /** Wide windows: shown next to the messages; null = none. */
    val sidePanel: (@Composable (Modifier) -> Unit)? = null,
    /** The top bar's name (instead of the agent's) and what tapping it does. */
    val name: String? = null,
    val onName: (() -> Unit)? = null,
)

class ConversationPaneActions(
    val onMenu: (() -> Unit)?,
    /** The way back to the list where the pane sits over it (iOS): a back arrow before the title; null = none (Android has the ☰). */
    val onBack: (() -> Unit)? = null,
    val onSend: (String) -> Boolean,
    val onStop: () -> Unit,
    val onLoadOlder: () -> Unit,
    val onRetry: () -> Unit,
    /** SPEC §123: a pick in the one reasoning selector (`off`, `on` or a level). */
    val onReasoningOption: (String) -> Unit = {},
    /** SPEC §842: a pick of the Style slider (the stop's id). */
    val onStyle: (Int) -> Unit = {},
    val onAttach: (List<PendingAttachment>) -> Unit,
    val onRemoveAttachment: (String) -> Unit,
    val onCancelEdit: () -> Unit,
    val onRename: () -> Unit,
    val onPin: (Boolean) -> Unit,
    val onArchive: (Boolean) -> Unit,
    val onMove: () -> Unit,
    val onExport: () -> Unit,
    val onDelete: () -> Unit,
    val onPromoteAll: () -> Unit,
    val onNotice: (String) -> Unit,
    val message: MessageActions,
    val onPickAgent: (String?) -> Unit = {},
    val onManageAgents: () -> Unit = {},
    val onStarter: (String) -> Unit = {},
    /** The top-bar selector: who answers ([agentId] null = the assistant). Reasoning is the composer's toggle. */
    val onPickModel: (agentId: String?) -> Unit = { a -> onPickAgent(a) },
    /** Sends the answer to a question card (SPEC §22). */
    val onAnswerAsk: ((io.github.enricof64.eri.shared.history.AskRequest, io.github.enricof64.eri.chat.conversation.AskDraft) -> Unit)? = null,
    val onDraftConsumed: () -> Unit = {},
    /** «Collega cartella…» (SPEC §21.11); null = not offered. */
    val onLinkFolder: (() -> Unit)? = null,
    val onUnlinkFolder: ((io.github.enricof64.eri.shared.history.KnowledgeFolder) -> Unit)? = null,
    /** The model selector (P3): null = «Automatico». */
    val onSelectModel: (String?) -> Unit = {},
    /** SPEC §73.3: the star of a cloud model in the picker. */
    val onTogglePin: ((String) -> Unit)? = null,
    /** «Chiedi un secondo parere a …» (SPEC §193.2): an API model's id. */
    val onSecondOpinion: (String, String) -> Unit = { _, _ -> },
    /** The «Deep Search» toggle (SPEC §29.1). */
    val onDeepSearch: (Boolean) -> Unit = {},
    /** «Genera immagine» on/off and its model (SPEC §712). */
    val onImageMode: (Boolean) -> Unit = {},
    val onImageModel: (String) -> Unit = {},
    val onConfirmPaid: () -> Unit = {},
    val onDismissPaid: () -> Unit = {},
    /** The chat's files (its project's folders and its own); null = not offered (a new chat). */
    val onChatFiles: (() -> Unit)? = null,
    /** «Approva» (already unlocked) / «Nega» on an approval card; null = read-only cards. */
    val onDecideApproval: ((id: String, approve: Boolean, remember: Boolean) -> Unit)? = null,
    /** SPEC §157.3: the picture of an approval card (ERI's browser page); null = none shown. */
    val loadApprovalImage: (suspend (id: String) -> ByteArray?)? = null,
    /** SPEC §312: the grouped approval card's actions (tick, approve selected after the unlock, deny); null = groups read-only. */
    val groupApprovals: GroupApprovalActions? = null,
    /** The in-chat voice mode: start, and the bar's buttons. */
    val voice: VoiceChatActions = VoiceChatActions(),
    /** «Condensa ora» in the context ring's popover (SPEC §34.2); null = not offered. */
    val onCondense: (() -> Unit)? = null,
    /** The «Mostra il ragionamento» switch of the chat menu (SPEC §37.3); null = not offered. */
    val onShowThinking: ((Boolean) -> Unit)? = null,
    /**
     * Focus mode (wide windows only, SPEC §78.5): hide or show the list on the
     * left; [focused] = it is hidden now. null = not offered (phone, folded).
     */
    val onFocus: (() -> Unit)? = null,
    val focused: Boolean = false,
    /** SPEC §350: X on the composer's chip. */
    val onCancelReply: () -> Unit = {},
    /**
     * SPEC §350.3: bring the quoted message [id] on screen (earlier pages loaded as needed): [onFound] gets its index in
     * the messages, [onMissing] is called when it is not on this branch; null = quotes not tappable.
     */
    val onRevealQuoted: ((id: String, onFound: (Int) -> Unit, onMissing: () -> Unit) -> Unit)? = null,
    /** SPEC §713: «Nuova chat temporanea» in the ⋮ popup; null = not offered (and the popup is as before). */
    val onTemporaryChat: (() -> Unit)? = null,
    /** SPEC §915: the chat board card's controls, and «read this board's snapshot» for a stored entry the phone has none of. */
    val board: BoardActions = BoardActions(),
    val onNeedBoard: ((String) -> Unit)? = null,
)

class VoiceChatActions(
    val onStart: () -> Unit = {},
    /** Back to the full-screen voice mode from the compact bar; null = no voice mode. */
    val onExpand: (() -> Unit)? = null,
    val onMic: () -> Unit = {},
    val onMute: () -> Unit = {},
    val onStop: () -> Unit = {},
    val onEnd: () -> Unit = {},
    /** ERI's voice level now (0..1), for the bar's meter. */
    val outputLevel: () -> Float = { 0f },
)

/** The orb's mode for the chat (empty-state hero, composer orb): thinking while ERI works, speaking while she writes. */
fun chatOrbMode(s: ConversationState): io.github.enricof64.eri.ui.components.OrbMode {
    val last = s.messages.lastOrNull()
    return when {
        last != null && last.role == Role.ASSISTANT && last.streaming && last.text.isNotEmpty() -> io.github.enricof64.eri.ui.components.OrbMode.SPEAKING
        s.busy -> io.github.enricof64.eri.ui.components.OrbMode.THINKING
        else -> io.github.enricof64.eri.ui.components.OrbMode.IDLE
    }
}

/**
 * The open conversation (redesign v1): top bar (☰, agent ▾ + title, ⋮ = the
 * chat popup), the messages, the composer card. The popup holds the context
 * (real window, «Condensa ora») and the chat's own actions.
 */
@Composable
fun ConversationPane(
    model: ConversationPaneModel,
    actions: ConversationPaneActions,
    modifier: Modifier = Modifier,
    /** The chat popup starts open (the debug gallery's screenshots). */
    popupOpen: Boolean = false,
) {
    val s = model.state
    model.modelChoice.confirm?.let { c -> PaidConfirmDialog(c, onConfirm = actions.onConfirmPaid, onDismiss = actions.onDismissPaid) }
    // One scroll state per conversation, born already at the end of its messages: no post-composition jump.
    // (Code's banner comes before the messages: its end is the list's last item, found by the effect below.)
    val convId = s.conversation?.id
    val startAtEnd = s.messages.isNotEmpty() && model.extras == null
    val list = if (model.slots?.temporary == true) remember(convId, startAtEnd) {
        LazyListState(firstVisibleItemIndex = if (startAtEnd) s.messages.size else 0)
    } else rememberSaveable(convId, startAtEnd, saver = LazyListState.Saver) {
        LazyListState(firstVisibleItemIndex = if (startAtEnd) s.messages.size else 0)
    }
    val scope = rememberCoroutineScope()
    val labels = ChatMarkdownLabels(
        copyCode = stringResource(Res.string.copy_code),
        copied = stringResource(Res.string.copied),
        code = stringResource(Res.string.code),
    )
    val c = BrainTheme.colors
    val replyNotFoundText = stringResource(Res.string.reply_not_found)
    val approvalNow by rememberApprovalClock(model.approvals.cards.isNotEmpty())
    val approvalRows = remember(model.approvals, approvalNow) { model.approvals.rows(approvalNow) }
    var popup by remember { mutableStateOf(popupOpen) }
    var composerHeight by remember { mutableIntStateOf(0) }

    // Newest at the bottom: follow the stream while the user is at the bottom.
    val atBottom by remember(list) {
        derivedStateOf {
            val info = list.layoutInfo
            val last = info.visibleItemsInfo.lastOrNull() ?: return@derivedStateOf true
            last.index >= info.totalItemsCount - 1
        }
    }
    // Follow the newest message unless the user dragged up to read; sending follows again.
    var follow by remember(s.conversation?.id) { mutableStateOf(true) }
    val focusManager = androidx.compose.ui.platform.LocalFocusManager.current
    val keyboard = androidx.compose.ui.platform.LocalSoftwareKeyboardController.current
    LaunchedEffect(list) {
        list.interactionSource.interactions.collect {
            if (it is DragInteraction.Start) {
                follow = false
                // iOS: reading means the keyboard goes away as soon as the user drags the messages
                if (dismissKeyboardOnListDrag()) { keyboard?.hide(); focusManager.clearFocus() }
            }
        }
    }
    LaunchedEffect(atBottom) { if (atBottom) follow = true }
    LaunchedEffect(s.busy) { if (s.busy) follow = true }
    val lastText = s.messages.lastOrNull()?.text?.length ?: 0
    // Code's banner comes before the messages: there the end is the list's last item
    // (an index past the end is clamped to it by the lazy list's measure)
    val endIndex = if (model.extras != null) Int.MAX_VALUE else s.messages.lastIndex + 1
    LaunchedEffect(s.messages.size, lastText, s.busy) {
        if (s.messages.isNotEmpty() && follow) list.scrollToItem(endIndex)
    }
    // Code (banner first): the end is only known after the first measure
    LaunchedEffect(s.conversation?.id) {
        if (s.messages.isNotEmpty() && model.extras != null) list.scrollToItem(endIndex)
    }
    // debug trace: the first frame that shows this conversation's messages
    LaunchedEffect(convId, s.messages.isNotEmpty()) {
        if (convId != null && s.messages.isNotEmpty()) {
            io.github.enricof64.eri.chat.conversation.OpenTrace.mark("first frame with ${s.messages.size} msgs")
            androidx.compose.runtime.withFrameNanos { }
            io.github.enricof64.eri.chat.conversation.OpenTrace.mark("next frame")
        }
    }
    // Older pages when the user scrolls up to the top (not on the first layout).
    LaunchedEffect(list, s.hasMore) {
        if (!s.hasMore) return@LaunchedEffect
        snapshotFlow { list.firstVisibleItemIndex <= 1 && list.isScrollInProgress }
            .distinctUntilChanged()
            .filter { it }
            .collect { actions.onLoadOlder() }
    }

    // one row per key, whatever the merges upstream did (a repeated key crashes the LazyColumn)
    // SPEC §393: the note for the model that repeats an approval's outcome is not drawn (its card shows it)
    val shown = remember(s.messages, model.approvals.cards) { io.github.enricof64.eri.chat.conversation.ApprovalNotes.visible(s.messages, model.approvals.cards) }
    val rows = remember(shown) { UniqueKeys.unique(shown, "conversation.render", UiMessage::listKey) }
    val lastAssistant = rows.indexOfLast { it.role == Role.ASSISTANT }
    // SPEC §915: a stored `board` entry is drawn as the board card once its snapshot is here; until then its own text shows
    val boardIds = remember(rows) { rows.mapNotNull { it.boardId }.distinct() }
    // how each approval ended, from the chat's own outcome entries (a board card's approval says «Denied», «Expired»…)
    val approvalOutcomes = remember(rows) {
        rows.filter { it.outcomes.isNotEmpty() }.flatMap { m -> m.outcomeApprovalIds.zip(m.outcomes.map { it.status }) }.toMap()
    }
    androidx.compose.runtime.LaunchedEffect(boardIds, model.boards.snapshots.keys) {
        boardIds.filter { it !in model.boards.snapshots }.forEach { actions.onNeedBoard?.invoke(it) }
    }
    val extras = model.extras
    val ringContext = s.context?.takeIf { !s.local && s.conversation != null && extras == null }
    val canPopup = !s.offlineCopy && (s.conversation != null || actions.onShowThinking != null || ringContext != null ||
        (actions.onTemporaryChat != null && extras == null && model.online && isNewChat(s)))
    val canSend = if (extras != null) extras.canSend else s.canSend
    val offlineSendBlocked = stringResource(Res.string.offline_send_blocked)
    val orbLink = chatOrbLink(s, model.online)
    // SPEC §350.3: tap on a quote → scroll to the original (the list's first row may be the «loading older» spinner)
    val reduceMotion = rememberReplyReduceMotion(actions.message.animations)
    val openQuote: ((String) -> Unit)? = actions.onRevealQuoted?.let { reveal ->
        { id: String ->
            follow = false
            reveal(id, { idx ->
                scope.launch {
                    val at = io.github.enricof64.eri.chat.conversation.ApprovalNotes.shiftedIndex(s.messages, shown, idx) + if (s.loadingOlder) 1 else 0
                    if (reduceMotion) list.scrollToItem(at) else list.animateScrollToItem(at)
                }
            }, { actions.onNotice(replyNotFoundText) })
        }
    }

    Box(modifier.fillMaxSize()) {
    Column(Modifier.fillMaxSize()) {
        if (model.slots?.focusMode != true) TopBar(model, actions, onPopup = if (canPopup) { { popup = true } } else null)
        if (!s.offlineCopy && extras == null && model.slots?.focusMode != true) ChatFolderBar(model.folders, actions.onUnlinkFolder.takeIf { s.canSend }, actions.onLinkFolder.takeIf { s.canSend },
            actions.onChatFiles.takeIf { s.conversation != null })
        // the server cannot be reached: one tap moves this chat to the phone's model (when it is there)
        val usePhone = { actions.onSelectModel(io.github.enricof64.eri.chat.conversation.ChatModels.PHONE) }
            .takeIf { model.modelChoice.localModel != null && !s.local }
        model.slots?.banner?.invoke()
        if (!model.online || s.offlineCopy) {
            // a chat that is open and loaded can still be written to: the queue sends it (not on a saved copy: its composer is not shown)
            val queues = model.queuesOffline && !s.offlineCopy && !s.phonePick && s.offlineRoute != io.github.enricof64.eri.chat.offline.ChatRoute.LOCAL
            OfflineBanner(if (s.phonePick) io.github.enricof64.eri.chat.offline.ChatRoute.LOCAL else s.offlineRoute, model.assistantName,
                onRetry = actions.onRetry, onUsePhone = usePhone, queues = queues)
        }
        // Code's header and live bars share the space left by the composer: the
        // Column measures the unweighted children first, so with these inside
        // the weighted block the composer is never squeezed off the screen when
        // the keyboard leaves little room (Fold cover screen, SPEC §148).
        Column(Modifier.weight(1f).fillMaxWidth().clipToBounds()) {
        extras?.header?.invoke()

        androidx.compose.foundation.layout.BoxWithConstraints(Modifier.weight(1f).fillMaxWidth()) {
        val side = extras?.sidePanel?.takeIf { maxWidth >= 840.dp }
        val panel = extras?.panel?.takeIf { side == null }
        Row(Modifier.fillMaxSize()) {
        if (panel != null) panel(Modifier.weight(1f).fillMaxHeight()) else Box(Modifier.weight(1f).fillMaxHeight()) {
            when {
                s.loading && s.messages.isEmpty() && extras == null -> OpeningSkeleton(Modifier.fillMaxSize())
                s.error != null && s.messages.isEmpty() && extras == null -> ErrorBox(s.error.orEmpty(), actions.onRetry, Modifier.align(Alignment.Center))
                s.messages.isEmpty() && extras == null && model.slots?.tailVisible != true -> EmptyChat(model, actions, Modifier.align(Alignment.Center))
            }
            // Only with messages: an empty list on top would swallow the taps of the
            // agent picker and the starters below it. Code always has its banner.
            // short fade-in whenever another conversation's content comes (not with animations off: scale 0 = instant)
            val hasRows = s.messages.isNotEmpty()
            val fade = remember(convId, hasRows) { androidx.compose.animation.core.Animatable(0.35f) }
            LaunchedEffect(convId, hasRows) { fade.animateTo(1f, androidx.compose.animation.core.tween(150)) }
            if (s.messages.isNotEmpty() || s.loadingOlder || extras != null || model.slots?.tailVisible == true) LazyColumn(
                state = list,
                contentPadding = PaddingValues(start = 18.dp, end = 18.dp, top = 8.dp, bottom = 16.dp),
                verticalArrangement = Arrangement.spacedBy(22.dp),
                modifier = Modifier.fillMaxSize().graphicsLayer { alpha = fade.value },
            ) {
                if (s.loadingOlder) item(key = "older") {
                    Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp, color = c.t2) }
                }
                extras?.listHead?.invoke(this)
                itemsIndexed(rows, key = { _, m -> m.listKey }) { i, m ->
                    // a new bubble fades in lightly and the rest slide into place; nothing moves under reduce-motion
                    val animate = if (reduceMotion) Modifier else brainAnimateItem()
                    Column(Modifier.fillMaxWidth().then(animate), horizontalAlignment = Alignment.CenterHorizontally) {
                        Box(Modifier.widthIn(max = 820.dp)) {
                            val replyOk = extras == null && model.online && actions.message.onReply != null &&
                                io.github.enricof64.eri.chat.conversation.ReplyQuote.canReply(s, m, editing = model.editing != null)
                            val flash by animateColorAsState(
                                if (model.highlightId == m.id) c.s3 else Color.Transparent,
                                if (reduceMotion) snap() else tween(250), label = "reply-flash")
                            val boardSnap = m.boardId?.let { model.boards.snapshots[it] }
                            if (boardSnap != null) {
                                BoardCard(boardSnap, model.boards.receivedAt[boardSnap.id] ?: kotlin.time.Clock.System.now().toEpochMilliseconds(),
                                    pending = model.approvals.cards.map { it.id }.toSet(), outcomes = approvalOutcomes, actions = actions.board)
                            } else
                            ReplySwipe(enabled = replyOk, reduceMotion = reduceMotion, onReply = { actions.message.onReply?.invoke(m) },
                                modifier = Modifier.clip(RoundedCornerShape(Radii.row)).background(flash)) {
                            MessageItem(
                                m = m,
                                assistantName = model.speaker,
                                isLastAssistant = i == lastAssistant,
                                orbLink = orbLink,
                                actions = actions.message,
                                status = when {
                                    !m.streaming -> null
                                    s.reattaching -> stringResource(Res.string.still_answering, io.github.enricof64.eri.shared.model.AssistantNames.isolate(model.speaker))
                                    else -> s.status
                                },
                                markdownLabels = labels,
                                reasoningModel = model.reasoningModel,
                                askAnswerable = m.ask != null && io.github.enricof64.eri.chat.conversation.AskCards.answerable(s, m) && model.online,
                                onAnswerAsk = actions.onAnswerAsk?.let { send -> { d -> m.ask?.let { send(it, d) } } },
                                askAnswer = if (m.ask != null) rows.getOrNull(i + 1)?.takeIf { it.role == Role.USER }?.text else null,
                                footer = extras?.messageFooter?.let { f -> { f(m) } },
                                statusFresh = s.statusFresh || s.reattaching,
                                turnStartedAt = s.turnStartedAt,
                                replyable = replyOk,
                                onOpenQuote = openQuote,
                            )
                            }
                        }
                        // SPEC §34.3: the older turns above are summarised from here on
                        if (m.id == s.condensedAfterId) CondensedDivider()
                    }
                }
                approvalRows.forEach { row ->
                    item(key = row.key) {
                        val animate = if (reduceMotion) Modifier else brainAnimateItem()
                        Box(Modifier.fillMaxWidth().then(animate), contentAlignment = Alignment.TopCenter) {
                            Box(Modifier.widthIn(max = 820.dp)) {
                                when (row) {
                                    is io.github.enricof64.eri.chat.conversation.ApprovalRow.Single -> {
                                        val card = row.card
                                        InlineApprovalCard(card, sending = card.id in model.approvals.sending,
                                            error = model.approvals.errors[card.id],
                                            onDecide = actions.onDecideApproval?.let { d -> { approve: Boolean, remember: Boolean -> d(card.id, approve, remember) } },
                                            loadImage = actions.loadApprovalImage)
                                    }
                                    is io.github.enricof64.eri.chat.conversation.ApprovalRow.Group ->
                                        GroupedApproval(row.group, row.ui, actions.groupApprovals)
                                    is io.github.enricof64.eri.chat.conversation.ApprovalRow.Result ->
                                        GroupedApprovalResult(row.id, row.ui, actions.groupApprovals)
                                }
                            }
                        }
                    }
                }
                extras?.listTail?.invoke(this)
                model.slots?.listTail?.invoke(this)
                item(key = "bottom") { Spacer(Modifier.height(1.dp)) }
            }
            androidx.compose.animation.AnimatedVisibility(visible = !atBottom && s.messages.isNotEmpty(), enter = fadeIn(), exit = fadeOut(),
                modifier = Modifier.align(Alignment.BottomCenter).padding(bottom = Space.sm)) {
                val label = stringResource(Res.string.scroll_to_bottom)
                Box(
                    Modifier.size(38.dp).clip(CircleShape).background(c.s1).border(1.dp, c.line2, CircleShape)
                        .clickable(role = androidx.compose.ui.semantics.Role.Button) { scope.launch { list.animateScrollToItem(if (model.extras != null) (list.layoutInfo.totalItemsCount - 1).coerceAtLeast(0) else s.messages.lastIndex + 1) } }
                        .semantics { contentDescription = label },
                    contentAlignment = Alignment.Center,
                ) { Icon(Icons.Rounded.KeyboardArrowDown, null, Modifier.size(20.dp), tint = c.t1) }
            }
        }
        if (side != null) {
            Box(Modifier.width(1.dp).fillMaxHeight().background(c.line))
            side(Modifier.weight(1f).fillMaxHeight())
        }
        }
        }
        extras?.aboveComposer?.invoke()
        model.slots?.aboveComposer?.invoke()
        }

        Box(Modifier.fillMaxWidth().onSizeChanged { composerHeight = it.height }, contentAlignment = Alignment.Center) {
        when {
            model.voiceChat != null -> Box(Modifier.widthIn(max = 860.dp)) {
                io.github.enricof64.eri.chat.voice.VoiceChatBar(
                    ui = model.voiceChat,
                    assistantName = model.speaker,
                    outputLevel = actions.voice.outputLevel,
                    onMic = actions.voice.onMic,
                    onMute = actions.voice.onMute,
                    onStop = actions.voice.onStop,
                    onEnd = actions.voice.onEnd,
                    onExpand = actions.voice.onExpand,
                )
            }
            canSend -> Box(Modifier.widthIn(max = 860.dp)) {
                Composer(
                    saveInput = model.slots?.temporary != true,
                    assistantName = model.speaker,
                    busy = ConversationReducer.running(s),
                    attachments = model.attachments,
                    attachmentLoads = model.attachmentLoads,
                    editing = model.editing,
                    reasoningOptions = model.thinking.options,
                    reasoningOption = model.thinking.option,
                    reasoningLocked = model.thinking.locked,
                    reasoningRecommended = model.thinking.recommended,
                    reasoningReplaced = model.thinking.replacedChoice,
                    onReasoningOption = actions.onReasoningOption,
                    styleOptions = model.thinking.styleOptions,
                    style = model.thinking.style,
                    onStyle = actions.onStyle,
                    deepSearch = model.deepSearch,
                    onDeepSearch = actions.onDeepSearch,
                    // not with the phone's model nor offline: the server draws
                    imageMode = model.imageMode.takeIf { !s.local && !s.phonePick && !s.offlineCopy && extras == null }
                        ?: io.github.enricof64.eri.chat.conversation.ImageModeUi(),
                    onImageMode = actions.onImageMode,
                    onImageModel = actions.onImageModel,
                    onAttach = actions.onAttach,
                    onRemoveAttachment = actions.onRemoveAttachment,
                    onCancelEdit = actions.onCancelEdit,
                    onSend = { t ->
                        if (!model.online && !s.local && !model.queuesOffline) {
                            // no host queue (a work space, ERI Brain): say why nothing happened instead of staying silent
                            if (model.slots == null) actions.onNotice(offlineSendBlocked)   // iOS (slots set) never had it
                            false
                        } else actions.onSend(t)
                    },
                    offlineLabel = when {
                        s.phonePick -> stringResource(Res.string.model_phone_composer, model.modelChoice.localModel.orEmpty())
                        s.local -> stringResource(Res.string.offline_composer)
                        else -> null
                    },
                    onStop = actions.onStop,
                    onNotice = actions.onNotice,
                    draft = model.draft,
                    onDraftConsumed = actions.onDraftConsumed,
                    onLinkFolder = actions.onLinkFolder.takeIf { !s.local },
                    models = model.modelChoice.models,
                    modelsUnavailable = model.modelChoice.registryFailed,
                    selectedModel = model.modelChoice.selected,
                    onSelectModel = actions.onSelectModel,
                    onSecondOpinion = actions.onSecondOpinion.takeIf { s.conversation != null && !s.local && !s.offlineCopy && s.conversation?.readOnly != true && s.messages.isNotEmpty() },
                    localModel = model.modelChoice.localModel,
                    defaultModel = model.modelChoice.defaultModel,
                    surface = model.modelChoice.surface,
                    spaceScoped = model.modelChoice.spaceScoped,
                    modelPins = model.modelChoice.pins,
                    onTogglePin = actions.onTogglePin,
                    chatTotal = model.modelChoice.total?.let { t -> stringResource(Res.string.model_chat_total, moneyText(t.amount, t.currency)) },
                    onVoiceChat = actions.voice.onStart.takeIf { model.voiceChatOffered },
                    contextRing = extras?.contextRing ?: ringContext?.let { ctx ->
                        @Composable { ChatContextRingButton(ctx, onClick = { popup = true }) }
                    },
                    orbMode = chatOrbMode(s),
                    orbLink = orbLink,
                    leadingChips = extras?.composerChips,
                    hint = extras?.composerHint,
                    sendWhileBusy = extras?.sendWhileBusy == true,
                    showDeepSearch = extras == null && model.deepSearchOffered,
                    reply = model.reply.takeIf { extras == null },
                    replyWhatsApp = io.github.enricof64.eri.chat.conversation.ReplyQuote.isWhatsApp(s.conversation),
                    onCancelReply = actions.onCancelReply,
                )
            }
            extras?.closedBar != null -> extras.closedBar.invoke()
            s.conversation != null && !s.offlineCopy -> ReadOnlyBar(canPromote = s.canPromote, onPromote = actions.onPromoteAll)
        }
        }
    }
    if (popup && canPopup) ChatPopup(model, actions, ringContext, bottomPx = composerHeight, onDismiss = { popup = false })
    }
}

/**
 * The top bar (56 dp): ☰ (the drawer, phones only), the agent (18 dp tile with
 * its initial, name, ▾ → Agenti) with the chat's title under it, ⋮ = the chat
 * popup (context + the chat's actions).
 */
@Composable
private fun TopBar(model: ConversationPaneModel, actions: ConversationPaneActions, onPopup: (() -> Unit)?) {
    val conv = model.state.conversation
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().height(56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        actions.onBack?.let { ChatIconButton(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.chat_back), it, iconSize = 23.dp) }
        actions.onMenu?.let { ChatIconButton(Icons.Rounded.Menu, stringResource(Res.string.open_menu), it, iconSize = 23.dp) }
        actions.onFocus?.let { toggle ->
            ChatIconButton(
                if (actions.focused) Icons.AutoMirrored.Rounded.MenuOpen else Icons.Rounded.CloseFullscreen,
                stringResource(if (actions.focused) Res.string.focus_off else Res.string.focus_on), toggle, iconSize = 22.dp,
            )
        }
        val agent = model.agent
        val extras = model.extras
        val name = extras?.name ?: agent?.name?.ifBlank { null } ?: model.assistantName
        val hint = if (extras?.name != null) name else stringResource(Res.string.gallery_switch, name)
        Column(
            Modifier.weight(1f).clip(RoundedCornerShape(Radii.iconTile))
                .clickable(onClickLabel = stringResource(Res.string.gallery_open)) { if (extras != null) extras.onName?.invoke() else actions.onManageAgents() }
                .semantics(mergeDescendants = true) { contentDescription = hint }
                .padding(horizontal = 4.dp, vertical = 2.dp),
            verticalArrangement = Arrangement.spacedBy(3.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Box(Modifier.size(18.dp).clip(RoundedCornerShape(Radii.tag)).background(c.s2), contentAlignment = Alignment.Center) {
                    Text(if (extras?.name != null) name.take(1) else AgentLook.glyph(agent, model.assistantName), style = BrainType.label.copy(fontSize = BrainFontSize.s11, fontWeight = FontWeight.SemiBold), color = c.t2)
                }
                Text(name, style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s16, letterSpacing = (-0.2).sp), color = c.t1, maxLines = 1,
                    overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                Icon(Icons.Rounded.ExpandMore, null, Modifier.size(18.dp), tint = c.t3)
            }
            val sub = listOfNotNull(
                model.space?.name,
                conv?.title?.ifBlank { null },
                model.project?.name,
                conv?.takeIf { it.visibility == "private" }?.let { stringResource(Res.string.space_chat_private_short) },
                conv?.takeIf { it.shared }?.let { stringResource(Res.string.shared_with, it.owner ?: "") },
                conv?.takeIf { it.readOnly }?.let { stringResource(Res.string.read_only) },
            )
            if (sub.isNotEmpty()) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(3.dp)) {
                    model.space?.let { io.github.enricof64.eri.ui.components.DataDot(io.github.enricof64.eri.ui.components.spaceTint(it), Modifier.padding(end = 2.dp), size = 7.dp) }
                    if (conv?.shared == true) Icon(Icons.Rounded.Groups, null, Modifier.size(13.dp), tint = c.t3)
                    if (conv?.readOnly == true) Icon(Icons.Rounded.Lock, null, Modifier.size(12.dp), tint = c.t3)
                    Text(sub.joinToString(" · "), style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
        if (onPopup != null) ChatIconButton(Icons.Rounded.MoreVert, stringResource(Res.string.more_actions), onPopup)
    }
}

/**
 * The chat popup (redesign v1, from ⋮ or the composer's ring): «Contesto
 * della conversazione» with the real window and «Condensa ora», then the
 * chat's own actions (show reasoning, rename, pin, archive, folders, move,
 * export, delete). Anchored above the composer, 14 dp from the sides.
 */
/** A chat with nothing saved and nothing typed in it yet: the only place a temporary chat can start (SPEC §713). */
internal fun isNewChat(s: io.github.enricof64.eri.chat.conversation.ConversationState): Boolean =
    s.conversation == null && s.messages.isEmpty() && !s.busy

@Composable
private fun ChatPopup(
    model: ConversationPaneModel,
    actions: ConversationPaneActions,
    context: io.github.enricof64.eri.shared.history.ChatContext?,
    bottomPx: Int,
    onDismiss: () -> Unit,
) {
    val s = model.state
    val conv = s.conversation
    val c = BrainTheme.colors
    val density = androidx.compose.ui.platform.LocalDensity.current
    PlatformBackHandler(onBack = onDismiss)
    Box(Modifier.fillMaxSize()) {
        Box(Modifier.fillMaxSize().clickable(interactionSource = remember { MutableInteractionSource() }, indication = null, onClick = onDismiss))
        val shape = RoundedCornerShape(Radii.card)
        Column(
            Modifier.align(Alignment.BottomCenter)
                .padding(start = 14.dp, end = 14.dp, top = 72.dp, bottom = with(density) { bottomPx.toDp() } + 8.dp)
                .widthIn(max = 560.dp).fillMaxWidth()
                .shadow(24.dp, shape, ambientColor = Color.Black.copy(alpha = 0.55f), spotColor = Color.Black.copy(alpha = 0.55f))
                .clip(shape).background(c.s1).border(1.dp, c.line2, shape)
                .verticalScroll(rememberScrollState())
                .padding(18.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (context != null) {
                ChatContextCard(context, condensing = s.condensing,
                    onCondense = actions.onCondense?.takeIf { model.online && !s.busy },
                    spend = model.modelChoice.total?.let { stringResource(Res.string.model_chat_total, moneyText(it.amount, it.currency)) })
            }
            val showThinking = actions.onShowThinking
            val rows = mutableListOf<@Composable () -> Unit>()
            // SPEC §713: not in ERI Code's chat (its sessions are the server's), and not while offline
            // only from a NEW chat: the hello of a temporary chat carries no conversation_id (400 ephemeral.unsupported), so a chat with
            // history can neither become temporary nor be taken back; the hint tells why the row is not offered once the chat has started
            actions.onTemporaryChat?.takeIf { model.extras == null && model.online && isNewChat(s) }?.let { temp ->
                rows += { PopupRow(Icons.Rounded.VisibilityOff, stringResource(Res.string.temp_chat_menu), onClick = { onDismiss(); temp() }) }
                rows += { Text(stringResource(Res.string.temp_chat_new_only_hint), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(start = 4.dp, bottom = 6.dp)) }
            }
            if (showThinking != null) rows += {
                PopupRow(Icons.Rounded.Psychology, stringResource(Res.string.show_thinking), onClick = { showThinking(!model.showThinking) },
                    trailing = { BrainSwitch(model.showThinking, { showThinking(it) }) })
            }
            if (conv != null) {
                rows += { PopupRow(Icons.Rounded.Edit, stringResource(Res.string.rename), onClick = { onDismiss(); actions.onRename() }) }
                rows += { PopupRow(Icons.Rounded.PushPin, stringResource(if (conv.pinned) Res.string.unpin else Res.string.pin), onClick = { onDismiss(); actions.onPin(!conv.pinned) }) }
                rows += {
                    PopupRow(if (conv.archived) Icons.Rounded.Unarchive else Icons.Rounded.Archive,
                        stringResource(if (conv.archived) Res.string.unarchive else Res.string.archive), onClick = { onDismiss(); actions.onArchive(!conv.archived) })
                }
                if (!conv.readOnly && model.extras == null) actions.onLinkFolder?.let { link ->
                    rows += { PopupRow(Icons.Rounded.CreateNewFolder, stringResource(Res.string.pf_link_chat), onClick = { onDismiss(); link() }) }
                }
                if (model.folders.isNotEmpty()) actions.onChatFiles?.let { open ->
                    rows += { PopupRow(Icons.Rounded.FolderOpen, stringResource(Res.string.pf_chat_files), onClick = { onDismiss(); open() }) }
                }
                if (!conv.readOnly && model.extras == null) rows += {
                    PopupRow(Icons.AutoMirrored.Rounded.DriveFileMove, stringResource(Res.string.move_to_project), onClick = { onDismiss(); actions.onMove() })
                }
                rows += { PopupRow(Icons.Rounded.IosShare, stringResource(Res.string.export_markdown), onClick = { onDismiss(); actions.onExport() }) }
                rows += { PopupRow(Icons.Rounded.Delete, stringResource(Res.string.delete), onClick = { onDismiss(); actions.onDelete() }, danger = true) }
            }
            if (rows.isNotEmpty()) {
                if (context != null) Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
                Overline(stringResource(Res.string.chat_popup_actions))
                Column { rows.forEach { it() } }
            }
        }
    }
}

@Composable
private fun PopupRow(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    onClick: () -> Unit,
    danger: Boolean = false,
    trailing: (@Composable () -> Unit)? = null,
) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().heightIn(min = 46.dp).clip(RoundedCornerShape(Radii.iconTile)).clickable(onClick = onClick).padding(horizontal = 4.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Icon(icon, null, Modifier.size(20.dp), tint = if (danger) c.rose else c.t2)
        Text(label, style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s14_5), color = if (danger) c.rose else c.t1, modifier = Modifier.weight(1f))
        trailing?.invoke()
    }
}

@Composable
private fun OfflineBanner(route: io.github.enricof64.eri.chat.offline.ChatRoute?, assistantName: String, onRetry: () -> Unit, onUsePhone: (() -> Unit)? = null, queues: Boolean = false) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 4.dp).clip(RoundedCornerShape(Radii.field)).background(c.s2)
            .padding(start = 14.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Rounded.CloudOff, null, Modifier.size(16.dp), tint = c.t2)
        Spacer(Modifier.width(Space.sm))
        val text = when {
            queues -> Res.string.offline_banner_queue
            else -> when (route) {
            io.github.enricof64.eri.chat.offline.ChatRoute.LOCAL -> Res.string.offline_banner_local
            io.github.enricof64.eri.chat.offline.ChatRoute.LOCAL_NOT_INSTALLED, io.github.enricof64.eri.chat.offline.ChatRoute.LOCAL_NO_MODEL -> Res.string.offline_unavailable
            else -> Res.string.offline_banner
            }
        }
        Text(stringResource(text, io.github.enricof64.eri.shared.model.AssistantNames.isolate(assistantName)), style = BrainType.meta, color = c.t1, modifier = Modifier.weight(1f))
        if (onUsePhone != null) {
            BrainButton(stringResource(Res.string.model_phone_use), onClick = onUsePhone, height = 32.dp)
            Spacer(Modifier.width(Space.xs))
        }
        BrainButton(stringResource(Res.string.retry), onClick = onRetry, filled = false, height = 32.dp)
    }
}

@Composable
private fun ReadOnlyBar(canPromote: Boolean, onPromote: () -> Unit) {
    NoticeBar(stringResource(Res.string.read_only_here), action = if (canPromote) stringResource(Res.string.promote_to_chat) else null, onAction = onPromote)
}

/** The bar in the composer's place when nothing can be sent here: a lock, why, maybe one action. */
@Composable
fun NoticeBar(text: String, action: String? = null, onAction: () -> Unit = {}) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(26.dp)
    Row(
        Modifier.fillMaxWidth().padding(start = 12.dp, end = 12.dp, top = 6.dp, bottom = 14.dp).clip(shape).background(c.s1)
            .border(1.dp, c.line2, shape).padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Rounded.Lock, null, Modifier.size(16.dp), tint = c.t3)
        Spacer(Modifier.width(Space.sm))
        Text(text, style = BrainType.meta, color = c.t2, modifier = Modifier.weight(1f))
        if (action != null) BrainButton(action, onClick = onAction, height = 34.dp)
    }
}

/**
 * The empty chat (redesign v1, greeting like Second Brain's Oggi): the 230 dp
 * interactive orb with its rings, «Buonasera, {nome}» (the name in the time-of-day
 * gradient), then who answers: «Chiedi qualcosa a {agente}» (it follows the orb's
 * state) with an agent's description under it, and the suggestion chips (its
 * starters; the assistant's own when it has none).
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun EmptyChat(model: ConversationPaneModel, actions: ConversationPaneActions, modifier: Modifier) {
    val project = model.project
    val agent = model.agent
    val c = BrainTheme.colors
    val mode = chatOrbMode(model.state)
    val tod = model.timeOfDay ?: remember { io.github.enricof64.eri.ui.theme.TimeOfDay.now() }
    Column(
        modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 18.dp).padding(bottom = 20.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        val link = chatOrbLink(model.state, model.online)
        EriHero(Modifier.orbLinkSemantics(link), size = 230.dp, mode = mode, onDevice = link.onDevice)
        io.github.enricof64.eri.ui.components.TimeOfDayGreeting(
            tod, model.userDisplayName,
            greeting = stringResource(greetingRes(tod)),
            textAlign = TextAlign.Center,
        )
        val title = when (mode) {
            io.github.enricof64.eri.ui.components.OrbMode.THINKING -> stringResource(Res.string.empty_title_thinking)
            else -> stringResource(Res.string.empty_title, io.github.enricof64.eri.shared.model.AssistantNames.isolate(model.speaker))
        }
        // a chat starts with the assistant introducing itself by name (the person's own, not «ERI»); an agent has its own hello
        if (agent == null && mode != io.github.enricof64.eri.ui.components.OrbMode.THINKING) {
            Text(stringResource(Res.string.empty_intro, io.github.enricof64.eri.shared.model.AssistantNames.isolate(model.speaker)), style = BrainType.bodySmall, color = c.t3, textAlign = TextAlign.Center)
        }
        // who answers: plain for ERI, a touch stronger for an agent (its description follows)
        Text(title, style = BrainType.body.copy(fontWeight = if (agent != null) FontWeight.Medium else FontWeight.Normal),
            color = if (agent != null) c.t1 else c.t2, textAlign = TextAlign.Center, modifier = Modifier.padding(top = 6.dp))
        val blurb = agent?.let { it.description.ifBlank { null } ?: stringResource(Res.string.agent_hello) }
        if (blurb != null) Text(blurb, style = BrainType.bodySmall.copy(lineHeight = 21.sp), color = c.t2, textAlign = TextAlign.Center,
            modifier = Modifier.widthIn(max = 300.dp))
        if (project != null) {
            Text(stringResource(Res.string.empty_chat_project, project.name), style = BrainType.meta, color = c.t3, textAlign = TextAlign.Center,
                modifier = Modifier.widthIn(max = 300.dp))
        }
        val starters = agent?.starters?.takeIf { it.isNotEmpty() }
            ?: if (agent == null) org.jetbrains.compose.resources.stringArrayResource(Res.array.assistant_suggestions).toList() else emptyList()
        if (starters.isNotEmpty() && model.state.canSend) {
            FlowRow(
                Modifier.padding(top = 16.dp).widthIn(max = 520.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                starters.take(if (agent == null) 3 else io.github.enricof64.eri.chat.agents.AgentForm.MAX_STARTERS).forEach { st ->
                    ChatChip(st, selected = false, onClick = { actions.onStarter(st) }, modifier = Modifier.widthIn(max = 300.dp))
                }
            }
        }
    }
}

/** The greeting of [tod] in the app's language (TimeOfDay.greeting is Italian only). */
fun greetingRes(tod: io.github.enricof64.eri.ui.theme.TimeOfDay): org.jetbrains.compose.resources.StringResource = when (tod) {
    io.github.enricof64.eri.ui.theme.TimeOfDay.MATTINA -> Res.string.greeting_morning
    io.github.enricof64.eri.ui.theme.TimeOfDay.POMERIGGIO -> Res.string.greeting_afternoon
    io.github.enricof64.eri.ui.theme.TimeOfDay.SERA -> Res.string.greeting_evening
    io.github.enricof64.eri.ui.theme.TimeOfDay.NOTTE -> Res.string.greeting_night
}

/**
 * What the pane shows between the tap and the first page: grey bars with the list's own
 * padding (18 dp sides, 8 dp top, 22 dp between rows), so nothing moves when the messages
 * arrive. No spinner: it flashed for a handful of frames.
 */
@Composable
private fun OpeningSkeleton(modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Column(modifier.padding(start = 18.dp, end = 18.dp, top = 8.dp), verticalArrangement = Arrangement.spacedBy(22.dp)) {
        listOf(0.55f to 38.dp, 0.95f to 86.dp, 0.4f to 38.dp, 0.9f to 110.dp).forEach { (w, h) ->
            Box(Modifier.fillMaxWidth(w).height(h).clip(RoundedCornerShape(Radii.row)).background(c.s1))
        }
    }
}
