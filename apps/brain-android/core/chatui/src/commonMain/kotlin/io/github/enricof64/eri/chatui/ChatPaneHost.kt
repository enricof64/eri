// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chat.conversation.ensureBoard
import io.github.enricof64.eri.chat.conversation.startBoard
import io.github.enricof64.eri.chat.conversation.stopBoard
import io.github.enricof64.eri.chat.conversation.stopBoardCard
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import kotlinx.coroutines.launch
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.ui.ConversationPane
import io.github.enricof64.eri.chat.ui.ConversationPaneActions
import io.github.enricof64.eri.chat.ui.ConversationPaneModel
import io.github.enricof64.eri.chat.ui.ConversationSlots
import io.github.enricof64.eri.chat.ui.GroupApprovalActions
import io.github.enricof64.eri.chat.ui.MessageActions
import io.github.enricof64.eri.chatui.offline.pendingTailItems
import io.github.enricof64.eri.chatui.resources.chat_attach_camera_denied
import io.github.enricof64.eri.chatui.resources.chat_attach_failed
import io.github.enricof64.eri.chatui.resources.chat_attach_too_big
import io.github.enricof64.eri.chatui.resources.chat_attach_too_many
import io.github.enricof64.eri.chatui.resources.chat_folders_failed
import io.github.enricof64.eri.chatui.resources.offline_attach_blocked
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_delete
import io.github.enricof64.eri.chatui.resources.chat_delete_body
import io.github.enricof64.eri.chatui.resources.chat_delete_title
import io.github.enricof64.eri.chatui.resources.temp_chat_confirm_body
import io.github.enricof64.eri.chatui.resources.temp_chat_confirm_end
import io.github.enricof64.eri.chatui.resources.temp_chat_confirm_title
import io.github.enricof64.eri.chat.conversation.answerPhoneRequest
import io.github.enricof64.eri.chatui.resources.chat_reply_assistant
import io.github.enricof64.eri.shared.history.ChatSource
import org.jetbrains.compose.resources.stringResource


/** Picks the agent with this id (null = the plain assistant) in the chat on screen or the new chat. */
fun ChatHost.pickAgentById(id: String?) { pickAgent(agents.value?.firstOrNull { it.id == id }) }

/**
 * The open chat of ERI Chat on iOS drawn by Android's shared [ConversationPane] (SPEC 700): the pane is fed by the host's
 * conversation view model the way `ChatHome` feeds it on Android. What the pane has no slot for (the offline banner, the queue of
 * waiting messages, the paid-model dialog of the iOS composer) is the next step; this is the adapter and its first screen.
 */
@Composable
fun ChatPane(host: ChatHost, modifier: Modifier = Modifier) {
    val normalConv = host.conv
    // SPEC §713 (plan B6): a temporary chat is a view model of its own on this same pane; `conv` is what the pane shows and acts on
    val tvm by normalConv.temporaryVm.collectAsState()
    val conv = tvm ?: normalConv
    val tmp = tvm != null
    var confirmEnd by remember { mutableStateOf(false) }
    tvm?.let { t ->
        val status by t.temporaryStatus.collectAsState()
        if (status.over || status.errorCode != null) {
            io.github.enricof64.eri.chat.temporary.TemporaryEndedPane(
                status, onClose = { host.closeTemporaryChat() }, onNew = { host.startTemporaryChat() }, modifier = modifier)
            return
        }
    }
    val cs by conv.state.collectAsState()
    // SPEC 760 (step C2): a Code conversation is the same pane with the session's extras; the session is followed while it is on screen
    val code = host.codeVm
    val codeSid = if (tmp) null else io.github.enricof64.eri.chat.code.CodeChat.sessionOf(cs.conversation)
    var codeTried by remember { mutableStateOf<String?>(null) }
    val leftCode = cs.conversation?.let { codeSid == null } ?: !cs.loading
    androidx.compose.runtime.LaunchedEffect(codeSid, leftCode, code) {
        val vm = code ?: return@LaunchedEffect
        when {
            codeSid != null -> if (vm.state.value.open?.session?.id != codeSid && codeTried != codeSid) { codeTried = codeSid; vm.open(codeSid) }
            leftCode -> { codeTried = null; vm.closeSession() }
        }
    }
    if (code != null && codeSid != null) { io.github.enricof64.eri.chatui.code.CodePaneHost(host, code, codeSid, modifier); return }
    val attachments by conv.attachments.collectAsState()
    val attachmentLoads by conv.attachmentLoads.collectAsState()
    val editing by conv.editing.collectAsState()
    val reasoning by conv.reasoning.collectAsState()
    val draft by conv.draft.collectAsState()
    val choice by conv.modelChoice.collectAsState()
    val thinking by conv.thinkingUi.collectAsState()
    val deep by conv.deepSearch.collectAsState()
    val imageMode by conv.imageMode.collectAsState()
    val hostApprovals by host.approvals.collectAsState()
    val tempApprovals by conv.approvals.collectAsState()
    val approvals = if (tmp) tempApprovals else hostApprovals
    val boardsUi by conv.boards.collectAsState()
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
    // the person's own name for the assistant (LocalAssistantName, set at each app root); the string is the fallback
    val speaker = io.github.enricof64.eri.ui.theme.LocalAssistantName.current.ifBlank { stringResource(Res.string.chat_reply_assistant) }
    val artifacts = io.github.enricof64.eri.chatui.artifacts.LocalArtifactCards.current
    val pdfPlatform = io.github.enricof64.eri.chatui.sources.LocalPdfPlatform.current
    var openPdf by remember { mutableStateOf<io.github.enricof64.eri.chat.conversation.PdfView?>(null) }
    val pdfOpen = openPdf
    if (pdfOpen != null && pdfPlatform != null) {
        androidx.compose.ui.window.Dialog(onDismissRequest = { openPdf = null },
            properties = androidx.compose.ui.window.DialogProperties(usePlatformDefaultWidth = false)) {
            io.github.enricof64.eri.chatui.sources.PdfPageScreen(pdfOpen, pdfPlatform) { openPdf = null }
        }
    }
    val attachmentImages = remember(host) { io.github.enricof64.eri.chat.ui.AttachmentImageLoader(local = { host.sentPreview(it) }) { id, thumb -> host.attachmentBytes(id, thumb) } }
    val focusOn = host.focus?.on?.collectAsState()?.value == true
    // SPEC §712: focus mode shows no chips, so the image mode cannot stay on out of sight
    androidx.compose.runtime.LaunchedEffect(focusOn) { if (focusOn) conv.setImageMode(false) }
    val roster by host.agents.collectAsState()
    // a short line over the field: a pick that did not go through, a dictation error, a condense that failed
    var notice by remember { mutableStateOf<String?>(null) }
    val tooMany = stringResource(Res.string.chat_attach_too_many)
    val tooBig = stringResource(Res.string.chat_attach_too_big)
    val cameraDenied = stringResource(Res.string.chat_attach_camera_denied)
    val attachFailed = stringResource(Res.string.chat_attach_failed)
    val foldersFailed = stringResource(Res.string.chat_folders_failed)
    val offlineFiles = stringResource(Res.string.offline_attach_blocked)
    androidx.compose.runtime.LaunchedEffect(host) {
        host.attachmentNotices.collect { n ->
            notice = when (n) {
                io.github.enricof64.eri.chatui.composer.AttachmentNotice.TOO_MANY -> tooMany
                io.github.enricof64.eri.chatui.composer.AttachmentNotice.TOO_BIG -> tooBig
                io.github.enricof64.eri.chatui.composer.AttachmentNotice.CAMERA_DENIED -> cameraDenied
                io.github.enricof64.eri.chatui.composer.AttachmentNotice.FAILED -> attachFailed
                io.github.enricof64.eri.chatui.composer.AttachmentNotice.FOLDERS_FAILED -> foldersFailed
                io.github.enricof64.eri.chatui.composer.AttachmentNotice.OFFLINE -> offlineFiles
            }
        }
    }
    androidx.compose.runtime.LaunchedEffect(notice) { if (notice != null) { kotlinx.coroutines.delay(5000); notice = null } }
    val condenseFailure by host.condenseFailure.collectAsState()
    val composerPlatform = remember(host) { io.github.enricof64.eri.chatui.composer.IosComposerPlatform(host) }
    androidx.compose.runtime.LaunchedEffect(host) { host.loadAgents() }
    var deleting by remember { mutableStateOf(false) }
    var renaming by remember { mutableStateOf(false) }
    var moving by remember { mutableStateOf(false) }
    val online = cs.canSend && !cs.loading
    val errs = rememberChatErrorTexts()
    val waiting = host.pendingHere(host.offlinePending.collectAsState().value, cs)
    val pendingNow = remember(waiting) { waiting }
    val approvalStrings = remember { io.github.enricof64.eri.chatui.approval.ApprovalStrings.forLanguage(host.language) }
    val tools = host.tools
    val linkedFolders = (cs.conversation?.knowledgeFolders ?: host.newChatFolders.collectAsState().value).map { io.github.enricof64.eri.shared.history.ChatFolder(it, fromProject = false) }
    val message = MessageActions(
        animations = animations,
        onCopy = { m -> clipboard.setText(AnnotatedString(m.text)) },
        onShare = { m -> share(m.text) },
        onEdit = if (tmp) { m -> conv.startEdit(m) } else if (cs.canSend && host.messageActions) { m -> host.startEdit(m) } else null,
        onReply = if (cs.canSend && host.messageActions && !tmp) { m -> host.startReply(m) } else null,
        onRegenerate = if (tmp) { m -> conv.regenerate(m) } else if (cs.canSend) { m -> host.regenerate(m) } else null,
        onReadAloud = readAloud?.let { r -> { m -> r.toggle(m.id, m.text) } },
        readingId = reading,
        onSwitchBranch = if (tmp) { id -> conv.switchBranch(id) } else if (!cs.offlineCopy && host.messageActions) { id -> host.switchBranch(id) } else null,
        onPromote = null,
        onReconnect = if (cs.lostTurnId != null) { _ -> host.retry() } else null,
        onCancelTimer = if (cs.conversation?.readOnly != true && !cs.offlineCopy && host.timersEnabled && !tmp) { t -> host.cancelTimer(t) } else null,
        onSource = { src: ChatSource ->
            if (sourceOpener != null && io.github.enricof64.eri.chat.conversation.ChatSources.action(src) is io.github.enricof64.eri.chat.conversation.SourceAction.OpenDocument) sourceOpener.open(src)
            else listOfNotNull(src.url, src.link).firstOrNull { it.startsWith("https://") || it.startsWith("http://") }?.let { u -> runCatching { uri.openUri(u) } }
        },
        showThinking = showThinking,
        onFeedback = null,
        onOpenArtifact = artifacts?.let { a -> { ref: io.github.enricof64.eri.shared.history.ArtifactRef -> a.open(ref) } },
        openArtifactId = artifacts?.viewer?.state?.collectAsState()?.value?.ref?.id,
        inlineCards = artifacts?.inlineCards,
        imageLoader = if (!cs.offlineCopy) attachmentImages else null,
        onOpenAttachment = if (!cs.offlineCopy) { a: io.github.enricof64.eri.shared.history.HistoryAttachment ->
            val pdfId = a.id?.takeIf { pdfPlatform != null && a.available && io.github.enricof64.eri.chat.conversation.PdfAttachments.isPdf(a) }
            // a PDF opens in the app (PDFKit), not in the browser; any failure falls back to the signed link below
            if (pdfId != null) scope.launch {
                val bytes = runCatching { host.attachmentBytes(pdfId, false) }.getOrNull()
                if (io.github.enricof64.eri.chat.conversation.PdfAttachments.acceptable(bytes))
                    openPdf = io.github.enricof64.eri.chat.conversation.PdfView(a.name, null, loading = false, bytes = bytes)
                else io.github.enricof64.eri.chat.conversation.openStoredAttachment(a, link = { host.attachmentUrl(it) },
                    open = { uri.openUri(it) }, unavailable = {})
            } else scope.launch {
                io.github.enricof64.eri.chat.conversation.openStoredAttachment(a, link = { host.attachmentUrl(it) },
                    open = { uri.openUri(it) }, unavailable = {})
            }
        } else null,
    )
    androidx.compose.runtime.CompositionLocalProvider(
        io.github.enricof64.eri.chat.ui.LocalComposerPlatform provides composerPlatform,
        // the unlock in front of an «Approve» (Face ID / passcode): once per call, a refusal lands in the notice line
        io.github.enricof64.eri.chat.ui.LocalUnlockThen provides { title, _, _, then -> host.unlockThen(title, then) },
    ) {
    ConversationPane(
        model = ConversationPaneModel(
            state = cs, attachments = attachments, attachmentLoads = attachmentLoads, editing = editing, reasoning = reasoning, reasoningModel = null,
            assistantName = speaker, online = online, project = null, draft = draft, modelChoice = choice, approvals = approvals, boards = boardsUi,
            deepSearch = deep, imageMode = imageMode,
            deepSearchOffered = host.composerEnabled, showThinking = showThinking, thinking = thinking, reply = reply?.quote?.takeIf { reply?.conversationId == cs.conversation?.id },
            highlightId = highlight,
            agents = roster.orEmpty(),
            agent = roster?.firstOrNull { it.id == cs.agentId },
            voiceChatOffered = host.voice != null && online && !io.github.enricof64.eri.chat.conversation.ConversationReducer.running(cs),
            folders = if (tools != null) linkedFolders else emptyList(),
            slots = ConversationSlots(
                focusMode = focusOn,
                temporary = tmp,
                banner = {
                    if (tmp) io.github.enricof64.eri.chat.temporary.TemporaryBanner(onEnd = { if (cs.messages.isNotEmpty()) confirmEnd = true else host.closeTemporaryChat() })
                    if (focusOn) io.github.enricof64.eri.chatui.focus.FocusBar(host, onBack = host::back)
                },
                tailVisible = pendingNow.isNotEmpty(),
                listTail = if (pendingNow.isNotEmpty()) ({ pendingTailItems(pendingNow, errs, host) }) else null,
                aboveComposer = {
                    notice?.let { NoticeLine(it, onDismiss = { notice = null }) }
                    condenseFailure?.let { f -> NoticeLine(stringResource(io.github.enricof64.eri.chatui.composer.condenseFailureText(f)), onDismiss = host::dismissCondenseFailure) }
                    cs.error?.takeIf { it.isNotBlank() && cs.messages.isNotEmpty() }?.let { NoticeLine(it, onDismiss = host::dismissError) }
                    io.github.enricof64.eri.chatui.approval.ApprovalNoticeLine(host, approvalStrings)
                },
            ),
        ),
        actions = ConversationPaneActions(
            onMenu = null,
            onBack = if (tmp) ({ if (cs.messages.isNotEmpty()) confirmEnd = true else host.closeTemporaryChat() }) else host::back,
            onTemporaryChat = if (tmp) null else host::startTemporaryChat,
            onSend = host::send,
            onStop = host::stop,
            onLoadOlder = host::loadOlder,
            onRetry = host::reload,
            onReasoningOption = conv::setReasoningOption,
            onStyle = conv::setStyle,
            onDeepSearch = conv::setDeepSearch,
            onImageMode = conv::setImageMode,
            onImageModel = conv::selectImageModel,
            onSelectModel = conv::selectModel,
            onTogglePin = conv::togglePin,
            onSecondOpinion = { id, q -> host.askSecondOpinion(id, question = q) },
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
            onNotice = { notice = it },
            message = message,
            voice = io.github.enricof64.eri.chat.ui.VoiceChatActions(onStart = host::startVoice),
            onPickAgent = { id -> if (tmp) conv.selectAgent(id) else host.pickAgentById(id) },
            onAnswerAsk = { ask, d -> host.answerAsk(ask, d) },
            onDraftConsumed = host::handBackConsumed,
            onLinkFolder = if (host.tools != null && online && !tmp) host::openFolderPicker else null,
            onUnlinkFolder = { f -> host.setFolders(linkedFoldersNow(cs, host).filterNot { it == f }) },
            // no lock to ask on this host: the card says «approve on the phone»
            onDecideApproval = if (host.canApprove) { id, approve, remember -> conv.decideApproval(id, approve, remember) } else null,
            // SPEC §915: the chat board card
            board = io.github.enricof64.eri.chat.ui.BoardActions(onStopAll = { conv.stopBoard(it) }, onStart = { conv.startBoard(it) },
                onStopCard = { b, c -> conv.stopBoardCard(b, c) }),
            onNeedBoard = { conv.ensureBoard(it) },
            loadApprovalImage = { id -> host.approvalImage(id) },
            groupApprovals = if (!host.canApprove) null else GroupApprovalActions(
                onToggle = host::toggleGroupItem, onSelectAll = host::selectAllGroup,
                onApprove = { g, ids -> host.decideGroupNow(g, approve = true, ids = ids) },
                onDenyAll = { g -> host.decideGroupNow(g, approve = false) },
                onDenyItem = { g, id -> host.decideGroupNow(g, approve = false, only = id) },
                onDismiss = host::dismissGroup,
            ),
        ),
        modifier = modifier,
    )
    }
    if (host.tools != null) io.github.enricof64.eri.chatui.composer.FolderPickerSheet(host.folderLink)
    tvm?.let { t ->
        val phoneAsk by t.phoneRequest.collectAsState()
        phoneAsk?.let { r -> io.github.enricof64.eri.chat.temporary.TemporaryPhoneDialog(r) { allow -> t.answerPhoneRequest(allow) } }
    }
    if (confirmEnd) io.github.enricof64.eri.chat.ui.ConfirmDialog(
        stringResource(Res.string.temp_chat_confirm_title), stringResource(Res.string.temp_chat_confirm_body), stringResource(Res.string.temp_chat_confirm_end),
        onDismiss = { confirmEnd = false }, onConfirm = { host.closeTemporaryChat() })
    if (renaming) cs.conversation?.let { c -> io.github.enricof64.eri.chat.ui.RenameDialog(c.title, onDismiss = { renaming = false }, onSave = { conv.rename(it) }) }
    if (moving) cs.conversation?.let { c -> io.github.enricof64.eri.chatui.more.MoveToProjectDialog(host, c, onDismiss = { moving = false }) }
    io.github.enricof64.eri.chat.ui.MoveConfirmDialog(host.moveFlow) { sid -> host.spaces?.workSpaces?.value?.firstOrNull { it.id == sid }?.name ?: "" }
    io.github.enricof64.eri.chat.ui.MovedSnackbar(host.moveFlow)
    if (deleting) io.github.enricof64.eri.chat.ui.ConfirmDialog(
        stringResource(Res.string.chat_delete_title), stringResource(Res.string.chat_delete_body), stringResource(Res.string.chat_delete),
        onDismiss = { deleting = false }, onConfirm = { deleting = false; conv.delete() })
}

/** The folders linked to the chat on screen: its own, or the ones picked for a new chat. */
private fun linkedFoldersNow(cs: io.github.enricof64.eri.chat.conversation.ConversationState, host: ChatHost) =
    cs.conversation?.knowledgeFolders ?: host.newChatFolders.value
