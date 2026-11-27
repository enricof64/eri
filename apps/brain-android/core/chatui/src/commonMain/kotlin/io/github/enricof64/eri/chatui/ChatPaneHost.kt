package io.github.enricof64.eri.chatui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.ui.ConversationPane
import io.github.enricof64.eri.chat.ui.ConversationPaneActions
import io.github.enricof64.eri.chat.ui.ConversationPaneModel
import io.github.enricof64.eri.chat.ui.GroupApprovalActions
import io.github.enricof64.eri.chat.ui.MessageActions
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_delete
import io.github.enricof64.eri.chatui.resources.chat_delete_body
import io.github.enricof64.eri.chatui.resources.chat_delete_title
import io.github.enricof64.eri.chatui.resources.chat_reply_assistant
import io.github.enricof64.eri.shared.history.ChatSource
import org.jetbrains.compose.resources.stringResource

/** DEBUG SEAM (`-eriDevPane YES`): the open chat is drawn by Android's shared conversation pane (SPEC 700). */
object ChatPaneSeam { var shared: Boolean = false }

/**
 * The open chat of ERI Chat on iOS drawn by Android's shared [ConversationPane] (SPEC 700): the pane is fed by the host's
 * conversation view model the way `ChatHome` feeds it on Android. What the pane has no slot for (the offline banner, the queue of
 * waiting messages, the paid-model dialog of the iOS composer) is the next step; this is the adapter and its first screen.
 */
@Composable
fun ChatPane(host: ChatHost, modifier: Modifier = Modifier) {
    val conv = host.conv
    val cs by conv.state.collectAsState()
    val attachments by conv.attachments.collectAsState()
    val editing by conv.editing.collectAsState()
    val reasoning by conv.reasoning.collectAsState()
    val draft by conv.draft.collectAsState()
    val choice by conv.modelChoice.collectAsState()
    val thinking by conv.thinkingUi.collectAsState()
    val deep by conv.deepSearch.collectAsState()
    val approvals by host.approvals.collectAsState()
    val showThinking by conv.showThinking.collectAsState()
    val reply by conv.replyTo.collectAsState()
    val highlight by conv.highlight.collectAsState()
    val animations by host.animations.collectAsState()
    val scope = rememberCoroutineScope()
    val clipboard = LocalClipboardManager.current
    val share = rememberShareText()
    val readAloud = rememberReadAloud()
    val reading = readAloud?.playing?.collectAsState()?.value
    val uri = androidx.compose.ui.platform.LocalUriHandler.current
    val sourceOpener = io.github.enricof64.eri.chatui.sources.LocalSourceOpener.current
    val speaker = stringResource(Res.string.chat_reply_assistant)
    var deleting by remember { mutableStateOf(false) }
    var renaming by remember { mutableStateOf(false) }
    var moving by remember { mutableStateOf(false) }
    val online = cs.canSend && !cs.loading
    val message = MessageActions(
        animations = animations,
        onCopy = { m -> clipboard.setText(AnnotatedString(m.text)) },
        onShare = { m -> share(m.text) },
        onEdit = if (cs.canSend && host.messageActions) { m -> host.startEdit(m) } else null,
        onReply = if (cs.canSend && host.messageActions) { m -> host.startReply(m) } else null,
        onRegenerate = if (cs.canSend) { m -> host.regenerate(m) } else null,
        onReadAloud = readAloud?.let { r -> { m -> r.toggle(m.id, m.text) } },
        readingId = reading,
        onSwitchBranch = if (!cs.offlineCopy && host.messageActions) { id -> host.switchBranch(id) } else null,
        onPromote = null,
        onReconnect = if (cs.lostTurnId != null) { _ -> host.retry() } else null,
        onCancelTimer = if (cs.conversation?.readOnly != true && !cs.offlineCopy && host.timersEnabled) { t -> host.cancelTimer(t) } else null,
        onSource = { src: ChatSource ->
            if (sourceOpener != null && io.github.enricof64.eri.chat.conversation.ChatSources.action(src) is io.github.enricof64.eri.chat.conversation.SourceAction.OpenDocument) sourceOpener.open(src)
            else listOfNotNull(src.url, src.link).firstOrNull { it.startsWith("https://") || it.startsWith("http://") }?.let { u -> runCatching { uri.openUri(u) } }
        },
        showThinking = showThinking,
        onFeedback = null,
    )
    ConversationPane(
        model = ConversationPaneModel(
            state = cs, attachments = attachments, editing = editing, reasoning = reasoning, reasoningModel = null,
            assistantName = speaker, online = online, project = null, draft = draft, modelChoice = choice, approvals = approvals,
            deepSearch = deep, showThinking = showThinking, thinking = thinking, reply = reply?.quote?.takeIf { reply?.conversationId == cs.conversation?.id },
            highlightId = highlight,
        ),
        actions = ConversationPaneActions(
            onMenu = null,
            onBack = host::back,
            onSend = host::send,
            onStop = host::stop,
            onLoadOlder = host::loadOlder,
            onRetry = host::reload,
            onReasoningOption = conv::setReasoningOption,
            onDeepSearch = conv::setDeepSearch,
            onSelectModel = conv::selectModel,
            onSecondOpinion = { host.askSecondOpinion(it) },
            onConfirmPaid = host::confirmPaid,
            onDismissPaid = host::dismissPaid,
            onCondense = host::condense,
            onShowThinking = conv::setShowThinking,
            onAttach = host::addAttachments,
            onRemoveAttachment = host::removeAttachment,
            onCancelEdit = conv::cancelEdit,
            onCancelReply = conv::cancelReply,
            onRevealQuoted = { id, found, missing -> conv.revealQuoted(id, found, missing) },
            onRename = { renaming = true },
            onPin = conv::setPinned,
            onArchive = conv::setArchived,
            onMove = { moving = true },
            onExport = conv::export,
            onDelete = { deleting = true },
            onPromoteAll = { host.promote() },
            onNotice = {},
            message = message,
            onPickAgent = conv::selectAgent,
            onAnswerAsk = { ask, d -> host.answerAsk(ask, d) },
            onDraftConsumed = host::handBackConsumed,
            onLinkFolder = if (host.tools != null && online) host::openFolderPicker else null,
            onDecideApproval = { id, approve, remember -> conv.decideApproval(id, approve, remember) },
            loadApprovalImage = { id -> host.approvalImage(id) },
            groupApprovals = GroupApprovalActions(
                onToggle = host::toggleGroupItem, onSelectAll = host::selectAllGroup,
                onApprove = { g, ids -> host.decideGroupNow(g, approve = true, ids = ids) },
                onDenyAll = { g -> host.decideGroupNow(g, approve = false) },
                onDenyItem = { g, id -> host.decideGroupNow(g, approve = false, only = id) },
                onDismiss = host::dismissGroup,
            ),
        ),
        modifier = modifier,
    )
    if (renaming) cs.conversation?.let { c -> io.github.enricof64.eri.chat.ui.RenameDialog(c.title, onDismiss = { renaming = false }, onSave = { conv.rename(it) }) }
    if (moving) cs.conversation?.let { c -> io.github.enricof64.eri.chatui.more.MoveToProjectDialog(host, c, onDismiss = { moving = false }) }
    if (deleting) io.github.enricof64.eri.chat.ui.ConfirmDialog(
        stringResource(Res.string.chat_delete_title), stringResource(Res.string.chat_delete_body), stringResource(Res.string.chat_delete),
        onDismiss = { deleting = false }, onConfirm = { deleting = false; conv.delete() })
}
