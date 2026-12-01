// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.chat.code.CodeTab
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.code.OpenSession
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.CodeFileEntry
import io.github.enricof64.eri.shared.history.CodeFileSource
import io.github.enricof64.eri.shared.history.CodeStatus
import org.jetbrains.compose.resources.stringResource

/**
 * What a Code session plugs into the chat's [ConversationPane]: the session
 * header (status, mode, project · model, «Modifiche»), QuERI's banner, the
 * approvals and the end of the session, how each turn ended, the live status
 * line and the terminal, the permission chip and the ring in the composer.
 * [o] null = the session is not open (gone, or not loaded yet).
 *
 * Shared by Android and iOS (SPEC 760): what each platform decides is passed in: the window's width and whether the keyboard is
 * open (the fold of the details), and [files], the «File» pane (its download is the platform's).
 */
@Composable
fun codeConversationExtras(
    o: OpenSession?,
    vm: CodeViewModel,
    onOpenCode: () -> Unit,
    onRetry: () -> Unit,
    screenWidthDp: Int,
    imeVisible: Boolean,
    files: @Composable (OpenSession, CodeViewModel) -> Unit,
): ConversationExtras {
    val name = stringResource(Res.string.code_chat_name)
    if (o == null) {
        val gone = stringResource(Res.string.code_chat_gone)
        return ConversationExtras(name = name, onName = onOpenCode, canSend = false, closedBar = { NoticeBar(gone) })
    }
    val closedText = when {
        o.loading -> stringResource(Res.string.code_chat_loading)
        o.loadFailed -> stringResource(Res.string.code_chat_load_failed)
        o.status == CodeStatus.PENDING_APPROVAL -> stringResource(Res.string.code_direct_waiting)
        else -> stringResource(Res.string.code_chat_closed)
    }
    val retry = stringResource(Res.string.retry)
    val hint = stringResource(when {
        o.session.awaitingFirstMessage -> Res.string.code_first_message_hint
        o.active -> Res.string.code_steer_hint
        else -> Res.string.code_message_hint
    })
    val tabPanel: (@Composable (Modifier) -> Unit)? = when (o.tab) {
        CodeTab.CHANGES -> { m -> Box(m) { ChangesPane(o, vm) } }
        CodeTab.PLAN -> if (o.hasPlan) { m -> Box(m) { PlanPane(o, vm) } } else null
        CodeTab.FILES -> { m -> Box(m) { files(o, vm) } }
        CodeTab.BOARD -> if (o.hasBoard) { m -> Box(m) { SessionBoardPane(vm.codeSource, o.session.id) } } else null
        CodeTab.ACTIVITY -> null
    }
    val fold = rememberCodeFold(o.session.id, screenWidthDp, imeVisible)
    return ConversationExtras(
        header = { CodeHeader(o, vm, fold) },
        listHead = { codeListHead(o, vm) },
        listTail = { codeListTail(o, vm) },
        messageFooter = { m -> io.github.enricof64.eri.chat.code.CodeChat.turnOf(m.id)?.let { i -> o.live.turns.getOrNull(i)?.let { t ->
            Column {
                OutcomeLine(t)
                RiskySummary(t.risky)
            }
        } } },
        aboveComposer = { CodeAboveComposer(o, vm, fold) },
        canSend = io.github.enricof64.eri.chat.code.CodeChat.canSend(o),
        closedBar = { NoticeBar(closedText, action = if (o.loadFailed) retry else null, onAction = onRetry) },
        composerChips = { CodeModeChip(o, vm); CodeModelChips(o, vm) },
        composerHint = hint,
        sendWhileBusy = true,
        contextRing = { CodeContextRing(o, vm) },
        panel = tabPanel,
        // Foldable inner screen / tablet: the changes (or the plan) next to the conversation
        sidePanel = { m ->
            LaunchedEffect(o.session.id) { if (o.diff == null) vm.loadDiff() }
            Box(m) {
                when {
                    o.tab == CodeTab.PLAN && o.hasPlan -> PlanPane(o, vm)
                    o.tab == CodeTab.FILES -> files(o, vm)
                    o.tab == CodeTab.BOARD && o.hasBoard -> SessionBoardPane(vm.codeSource, o.session.id)
                    else -> ChangesPane(o, vm)
                }
            }
        },
        name = name,
        onName = onOpenCode,
    )
}

/** The fold of one session: narrow window or keyboard open = folded (rules in [CodeFold]). */
@Composable
private fun rememberCodeFold(sessionId: String, screenWidthDp: Int, ime: Boolean): CodeFoldUi {
    val narrow = io.github.enricof64.eri.chat.code.CodeFold.narrow(screenWidthDp)
    var details by remember(sessionId) { mutableStateOf(io.github.enricof64.eri.chat.code.CodeFold.State()) }
    var live by remember(sessionId) { mutableStateOf(io.github.enricof64.eri.chat.code.CodeFold.State()) }
    LaunchedEffect(ime) {
        if (!ime) {
            details = io.github.enricof64.eri.chat.code.CodeFold.imeClosed(details)
            live = io.github.enricof64.eri.chat.code.CodeFold.imeClosed(live)
        }
    }
    return CodeFoldUi(
        details = details.open(narrow, ime),
        live = live.open(narrow, ime),
        onDetails = { details = io.github.enricof64.eri.chat.code.CodeFold.toggle(details, narrow, ime) },
        onLive = { live = io.github.enricof64.eri.chat.code.CodeFold.toggle(live, narrow, ime) },
    )
}

/**
 * «File» of a session (SPEC §147): its workspace, read-only. [download] saves one file where the platform keeps downloads (null = no
 * download button's action: the platform has none yet) and says what it did through [toast].
 */
@Composable
fun CodeFilesPane(
    o: OpenSession,
    vm: CodeViewModel,
    toast: (String) -> Unit,
    download: (suspend (entry: CodeFileEntry, src: CodeFileSource) -> Unit)?,
) {
    val src = io.github.enricof64.eri.shared.history.CodeFiles.session(o.session.id, o.session.spaceId) ?: return
    val locked = stringResource(Res.string.code_files_locked)
    val tooLarge = stringResource(Res.string.code_files_too_large)
    val binary = stringResource(Res.string.code_files_binary)
    val labels = io.github.enricof64.eri.ui.components.FileBrowserLabels(
        root = stringResource(Res.string.code_files_root),
        up = stringResource(Res.string.code_files_up),
        empty = stringResource(Res.string.code_files_empty),
        loading = stringResource(Res.string.code_chat_loading),
        noFolder = stringResource(Res.string.code_files_empty),
        truncated = stringResource(Res.string.code_files_truncated),
        locked = stringResource(Res.string.code_files_locked),
        ignored = stringResource(Res.string.code_files_ignored),
        download = stringResource(Res.string.code_files_download),
        downloading = stringResource(Res.string.code_files_downloading),
        close = stringResource(Res.string.code_files_close),
        tooLarge = stringResource(Res.string.code_files_too_large),
        hint = stringResource(Res.string.code_files_hint),
        textCut = stringResource(Res.string.code_files_text_cut),
        markdown = io.github.enricof64.eri.ui.components.ChatMarkdownLabels(
            stringResource(Res.string.copy_code), stringResource(Res.string.copied), stringResource(Res.string.code)),
    )
    io.github.enricof64.eri.ui.components.FileBrowser(
        key = src.id,
        rootName = o.session.path.orEmpty(),
        labels = labels,
        load = { path, _ -> vm.browseFiles(src, path) },
        preview = { e, _ -> vm.previewFile(src, e.path) },
        download = { e, _ ->
            try {
                download?.invoke(e, src)
            } catch (x: kotlinx.coroutines.CancellationException) {
                throw x
            } catch (x: Throwable) {
                toast(codeFileError(x, locked, tooLarge, binary) ?: vm.describeError(x))
            }
        },
        errorText = { codeFileError(it, locked, tooLarge, binary) ?: vm.describeError(it) },
    )
}

private fun codeFileError(e: Throwable, locked: String, tooLarge: String, binary: String): String? {
    val api = e as? io.github.enricof64.eri.shared.net.BrainApiException ?: return null
    return when {
        api.code == "browse.locked" -> locked
        api.code == "browse.too_large" || api.status == 413 -> tooLarge
        api.code == "browse.binary" || api.status == 415 -> binary
        else -> null
    }
}
