// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.code

import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.ime
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.text.AnnotatedString
import io.github.enricof64.eri.chat.code.CodeChat
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chat.ui.ComposerPlatform
import io.github.enricof64.eri.chat.ui.ComposerPlatformProvider
import io.github.enricof64.eri.chat.ui.ConfirmDialog
import io.github.enricof64.eri.chat.ui.ConversationPane
import io.github.enricof64.eri.chat.ui.ConversationPaneActions
import io.github.enricof64.eri.chat.ui.ConversationPaneModel
import io.github.enricof64.eri.chat.ui.ConversationSlots
import io.github.enricof64.eri.chat.ui.LocalCodeHost
import io.github.enricof64.eri.chat.ui.LocalComposerPlatform
import io.github.enricof64.eri.chat.ui.MessageActions
import io.github.enricof64.eri.chat.ui.RenameDialog
import io.github.enricof64.eri.chat.ui.CodeFilesPane
import io.github.enricof64.eri.chat.ui.DirectExecResultDialog
import io.github.enricof64.eri.chat.ui.codeConversationExtras
import io.github.enricof64.eri.chat.ui.codeNoticeTexts
import io.github.enricof64.eri.chatui.ChatHost
import io.github.enricof64.eri.chatui.NoticeLine
import io.github.enricof64.eri.chatui.composer.IosComposerPlatform
import io.github.enricof64.eri.chatui.composer.PickKind
import io.github.enricof64.eri.chatui.composer.PickResult
import io.github.enricof64.eri.chatui.panel.PanelNotice
import io.github.enricof64.eri.chatui.rememberReadAloud
import io.github.enricof64.eri.chatui.rememberShareText
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.code_attach_limit
import io.github.enricof64.eri.chatui.resources.code_chat_name
import io.github.enricof64.eri.chatui.resources.code_delete
import io.github.enricof64.eri.chatui.resources.code_delete_text
import io.github.enricof64.eri.chatui.resources.delete
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/**
 * An open ERI Code session on iOS (SPEC 760, step C2): the chat's own [ConversationPane] fed by the Code session, as Android's `ChatHome.CodePane`
 * does (SPEC §91): the conversation's messages and composer with Code's extras (header, modes, approvals, live status, terminal, the changes,
 * plan and files) plugged in. The conversation view model is the host's [ChatHost.conv]; the session is followed by [vm].
 */
@Composable
internal fun CodePaneHost(host: ChatHost, vm: CodeViewModel, codeSid: String?, modifier: Modifier = Modifier) {
    val conv = host.conv
    val cs by conv.state.collectAsState()
    val st by vm.state.collectAsState()
    val o = st.open?.takeIf { codeSid == null || it.session.id == codeSid }
    val pending by vm.pendingFiles.collectAsState()
    val scope = rememberCoroutineScope()
    val clipboard = LocalClipboardManager.current
    val uri = LocalUriHandler.current
    val share = rememberShareText()
    val readAloud = rememberReadAloud()
    val reading = readAloud?.playing?.collectAsState()?.value
    val showThinking by conv.showThinking.collectAsState()
    val animations by host.animations.collectAsState()
    var notice by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(notice) { if (notice != null) { kotlinx.coroutines.delay(5000); notice = null } }
    val panelNotice = remember { PanelNotice() }
    val noticeText = codeNoticeTexts()
    val noticeNow by rememberUpdatedState(noticeText)
    LaunchedEffect(vm) { vm.notices.collect { notice = noticeNow(it) } }
    LaunchedEffect(panelNotice.text) { panelNotice.text?.let { notice = it; panelNotice.text = null } }
    val attachLimit = stringResource(Res.string.code_attach_limit)
    val codeName = stringResource(Res.string.code_chat_name)
    val reopen: () -> Unit = { (o?.session?.id ?: codeSid)?.let { id -> vm.open(id) } }
    var renaming by remember { mutableStateOf(false) }
    var deleting by remember { mutableStateOf(false) }
    val codeHost = remember(scope, host) { IosCodeHost(scope, host.deviceGate, panelNotice, { u -> uri.openUri(u) }, { t -> clipboard.setText(AnnotatedString(t)) }) }
    val platform = remember(host, vm, scope) { IosCodeComposerPlatform(host, vm, scope, attachLimit) { notice = it } }
    val widthDp = with(LocalDensity.current) { LocalWindowInfo.current.containerSize.width.toDp().value.toInt() }
    val ime = WindowInsets.ime.getBottom(LocalDensity.current) > 0
    val online = !cs.offlineCopy

    CompositionLocalProvider(LocalCodeHost provides codeHost, LocalComposerPlatform provides platform) {
        ConversationPane(
            model = ConversationPaneModel(
                state = CodeChat.chatState(cs, o),
                attachments = pending.map { f ->
                    PendingAttachment(f.name, f.uri ?: "", f.name, if (f.image) "image/*" else "application/octet-stream", f.bytes.size.toLong())
                },
                editing = null, reasoning = false, reasoningModel = null, assistantName = codeName, online = online, project = null,
                extras = codeConversationExtras(o, vm, onOpenCode = { host.back() }, onRetry = reopen, screenWidthDp = widthDp, imeVisible = ime) { open, model ->
                    CodeFilesPane(open, model, toast = { notice = it }, download = null)
                },
                slots = ConversationSlots(aboveComposer = { notice?.let { NoticeLine(it, onDismiss = { notice = null }) } }),
            ),
            actions = ConversationPaneActions(
                onMenu = null,
                onBack = host::back,
                onSend = { t -> if (o?.busy == null) vm.send(t) else false },
                onStop = vm::abort,
                onLoadOlder = {},
                onRetry = { conv.reload(); reopen() },
                onAttach = {},
                onRemoveAttachment = vm::removePendingFile,
                onCancelEdit = {},
                onRename = { renaming = true },
                onPin = conv::setPinned,
                onArchive = conv::setArchived,
                onMove = {},
                onExport = conv::export,
                onDelete = { deleting = true },
                onPromoteAll = {},
                onNotice = { notice = it },
                message = MessageActions(
                    animations = animations,
                    onCopy = { m -> clipboard.setText(AnnotatedString(m.text)) },
                    onShare = { m -> share(m.text) },
                    onEdit = null,
                    onRegenerate = null,
                    onReadAloud = readAloud?.let { r -> { m -> r.toggle(m.id, m.text) } },
                    readingId = reading,
                    onSwitchBranch = null,
                    onPromote = null,
                    showThinking = showThinking,
                ),
            ),
            modifier = modifier,
        )
    }
    // SPEC §27.10: the `!` bypass's answer is a dialog, not a chat bubble
    o?.directExecOutput?.let { out -> DirectExecResultDialog(out, onDismiss = vm::dismissDirectExecOutput) }
    if (renaming) cs.conversation?.let { c -> RenameDialog(c.title, onDismiss = { renaming = false }, onSave = { conv.rename(it) }) }
    if (deleting) ConfirmDialog(
        title = stringResource(Res.string.code_delete), text = stringResource(Res.string.code_delete_text), confirm = stringResource(Res.string.delete),
        onDismiss = { deleting = false },
    ) {
        // the session (and its workspace) goes, and the chat to the bin
        deleting = false
        if (st.open != null) vm.delete()
        conv.delete()
    }
}

/**
 * What the shared composer asks of iOS in a Code session: the dictation and the camera are the chat's ([IosComposerPlatform]); what is picked is
 * read at once and joins the session's pending files ([CodeViewModel.addPendingFile], ten at most, as Android's), not the chat's attachments.
 */
internal class IosCodeComposerPlatform(
    private val host: ChatHost,
    private val vm: CodeViewModel,
    private val scope: kotlinx.coroutines.CoroutineScope,
    private val limitMessage: String,
    private val notice: (String) -> Unit,
) : ComposerPlatform by IosComposerPlatform(host), ComposerPlatformProvider {
    @Composable
    override fun provide(onAttach: (List<PendingAttachment>) -> Unit, onNotice: (String) -> Unit, onText: (String) -> Unit): ComposerPlatform {
        // the dictation's text goes into the field (the chat's own provider wires it); the pickers are this class's
        IosComposerPlatform(host).provide(onAttach, onNotice, onText)
        return this
    }

    override fun pickPhotos() { pick(PickKind.PHOTOS) }
    override fun takePhoto() { pick(PickKind.CAMERA) }
    override fun pickFiles() { pick(PickKind.FILES) }

    private fun pick(kind: PickKind) {
        val t = host.tools ?: return
        val room = 10 - vm.pendingFiles.value.size
        if (room <= 0) { notice(limitMessage); return }
        val done: (PickResult) -> Unit = { r ->
            if (r is PickResult.Picked) scope.launch {
                r.items.forEach { a ->
                    runCatching { t.read(a) }.onSuccess { b -> vm.addPendingFile(a.name, b.bytes, a.isImage, a.uri) }
                }
                t.release(r.items)
            }
        }
        when (kind) {
            PickKind.PHOTOS -> t.pickPhotos(room, done)
            PickKind.CAMERA -> t.takePhoto(done)
            PickKind.FILES -> t.pickFiles(room, done)
        }
    }
}
