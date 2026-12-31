// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.ui.CodePage
import io.github.enricof64.eri.chat.ui.LocalCodeHost
import io.github.enricof64.eri.chat.ui.codeNoticeTexts
import io.github.enricof64.eri.chatui.panel.PanelArea
import io.github.enricof64.eri.chatui.panel.PanelContext
import io.github.enricof64.eri.chatui.panel.PanelNoticeLine
import io.github.enricof64.eri.chatui.panel.PanelRegistry
import io.github.enricof64.eri.chatui.panel.rememberPanelNotice
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.codeui_status_denied
import io.github.enricof64.eri.chatui.resources.codeui_status_discarded
import io.github.enricof64.eri.chatui.resources.codeui_status_done
import io.github.enricof64.eri.chatui.resources.codeui_status_error
import io.github.enricof64.eri.chatui.resources.codeui_status_idle
import io.github.enricof64.eri.chatui.resources.codeui_status_queued
import io.github.enricof64.eri.chatui.resources.codeui_status_running
import io.github.enricof64.eri.chatui.resources.codeui_status_waiting
import io.github.enricof64.eri.chatui.resources.panel_nav_code
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/**
 * The «Code» tile of the side panel: the person's ERI Code sessions (SPEC §292, §297), Android's own [CodePage] over the shared [CodeViewModel]
 * (SPEC 750). It registers under the id `code` ([PanelRegistry.CODE]) and replaces the placeholder. A session opens in the chat's pane
 * (SPEC 760, step C2): the view model opens it and `ChatFull` brings its conversation into the pane.
 */
class CodeArea(val vm: CodeViewModel) : PanelArea {
    override val id: String get() = PanelRegistry.CODE
    override val icon: ImageVector get() = Icons.Rounded.Code

    @Composable
    override fun label(): String = stringResource(Res.string.panel_nav_code)

    @Composable
    override fun Page(ctx: PanelContext) {
        val scope = rememberCoroutineScope()
        val notice = rememberPanelNotice()
        val noticeText = codeNoticeTexts()
        val noticeNow by rememberUpdatedState(noticeText)
        LaunchedEffect(vm) { vm.notices.collect { notice.text = noticeNow(it) } }
        val uri = LocalUriHandler.current
        val clipboard = LocalClipboardManager.current
        val codeHost = remember(scope, uri, clipboard) { IosCodeHost(scope, ctx.controller.deviceGate, notice, { u -> uri.openUri(u) }, { t -> clipboard.setText(AnnotatedString(t)) }) }
        CompositionLocalProvider(LocalCodeHost provides codeHost) {
            Box(Modifier.fillMaxSize()) {
                CodePage(vm, onClose = ctx.close, onOpenSession = { s -> vm.open(s.id, s); ctx.close() })
                PanelNoticeLine(notice, Modifier.align(Alignment.BottomCenter))
            }
        }
    }
}

/** The session's state: a small tag; the colour is data (running aqua, waiting amber, idle lilac, error rose). */
@Composable
internal fun StatusChip(status: String) {
    val c = BrainTheme.colors
    val label = stringResource(
        when (status) {
            CodeStatus.RUNNING, CodeStatus.STARTING -> Res.string.codeui_status_running
            CodeStatus.QUEUED -> Res.string.codeui_status_queued
            CodeStatus.WAITING_APPROVAL, CodeStatus.PENDING_APPROVAL -> Res.string.codeui_status_waiting
            CodeStatus.FINISHED -> Res.string.codeui_status_done
            CodeStatus.DISCARDED -> Res.string.codeui_status_discarded
            CodeStatus.DENIED -> Res.string.codeui_status_denied
            CodeStatus.ERROR -> Res.string.codeui_status_error
            else -> Res.string.codeui_status_idle
        },
    )
    val fg = when (CodeRules.tone(status)) {
        CodeRules.Tone.ACTIVE -> c.aqua
        CodeRules.Tone.WAITING -> c.amber
        CodeRules.Tone.IDLE -> c.lilac
        CodeRules.Tone.DONE -> c.t2
        CodeRules.Tone.BAD -> c.rose
    }
    Text(
        label, style = BrainType.mono.copy(fontSize = BrainFontSize.s11, lineHeight = 18.sp), color = fg, maxLines = 1,
        modifier = Modifier.height(18.dp).clip(RoundedCornerShape(5.dp)).background(c.s2).padding(horizontal = 6.dp),
    )
}
