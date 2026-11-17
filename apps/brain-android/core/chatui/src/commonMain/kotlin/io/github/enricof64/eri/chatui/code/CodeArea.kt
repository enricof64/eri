package io.github.enricof64.eri.chatui.code

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chatui.panel.PanelArea
import io.github.enricof64.eri.chatui.panel.PanelContext
import io.github.enricof64.eri.chatui.panel.PanelMarker
import io.github.enricof64.eri.chatui.panel.PanelPageHeader
import io.github.enricof64.eri.chatui.panel.PanelRegistry
import io.github.enricof64.eri.chatui.panel.Body
import io.github.enricof64.eri.chatui.panel.rememberPanelLoad
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_error_generic
import io.github.enricof64.eri.chatui.resources.chat_offline_body
import io.github.enricof64.eri.chatui.resources.codeui_ago_d
import io.github.enricof64.eri.chatui.resources.codeui_ago_h
import io.github.enricof64.eri.chatui.resources.codeui_ago_min
import io.github.enricof64.eri.chatui.resources.codeui_ago_now
import io.github.enricof64.eri.chatui.resources.codeui_empty
import io.github.enricof64.eri.chatui.resources.codeui_field_branch
import io.github.enricof64.eri.chatui.resources.codeui_field_model
import io.github.enricof64.eri.chatui.resources.codeui_field_pr
import io.github.enricof64.eri.chatui.resources.codeui_field_project
import io.github.enricof64.eri.chatui.resources.codeui_forbidden
import io.github.enricof64.eri.chatui.resources.codeui_last_message
import io.github.enricof64.eri.chatui.resources.codeui_not_configured
import io.github.enricof64.eri.chatui.resources.codeui_refresh
import io.github.enricof64.eri.chatui.resources.codeui_session_error
import io.github.enricof64.eri.chatui.resources.codeui_sessions
import io.github.enricof64.eri.chatui.resources.codeui_status_denied
import io.github.enricof64.eri.chatui.resources.codeui_status_discarded
import io.github.enricof64.eri.chatui.resources.codeui_status_done
import io.github.enricof64.eri.chatui.resources.codeui_status_error
import io.github.enricof64.eri.chatui.resources.codeui_status_idle
import io.github.enricof64.eri.chatui.resources.codeui_status_queued
import io.github.enricof64.eri.chatui.resources.codeui_status_running
import io.github.enricof64.eri.chatui.resources.codeui_status_waiting
import io.github.enricof64.eri.chatui.resources.codeui_sub
import io.github.enricof64.eri.chatui.resources.codeui_work
import io.github.enricof64.eri.chatui.resources.panel_nav_code
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * The «Code» tile of the side panel: the person's ERI Code sessions (SPEC §292, §297). It registers under the id
 * `code` ([PanelRegistry.CODE]) and replaces the placeholder; the chat list's Code rows open it through
 * `ChatController.codeHook` ([openSession]).
 */
class CodeArea(val controller: CodeController) : PanelArea {
    override val id: String get() = PanelRegistry.CODE
    override val icon: ImageVector get() = Icons.Rounded.Code

    @Composable
    override fun label(): String = stringResource(Res.string.panel_nav_code)

    @Composable
    override fun Page(ctx: PanelContext) {
        val open by controller.open.collectAsState()
        LaunchedEffect(Unit) { controller.ensureLoaded() }
        val id = open
        if (id == null) CodeList(controller, ctx.close) else CodeSessionSummary(controller, id)
    }
}

@Composable
private fun CodeList(controller: CodeController, onClose: () -> Unit) {
    val c = BrainTheme.colors
    val s by controller.list.collectAsState()
    Column(Modifier.fillMaxSize().background(c.bg)) {
        PanelPageHeader(
            stringResource(Res.string.panel_nav_code), onClose, subtitle = stringResource(Res.string.codeui_sub),
            action = {
                IconButton(onClick = controller::refresh) { Icon(Icons.Rounded.Refresh, stringResource(Res.string.codeui_refresh), tint = c.t1) }
            },
        )
        when {
            s.access == CodeAccess.FORBIDDEN -> Notice(stringResource(Res.string.codeui_forbidden))
            s.access == CodeAccess.NOT_CONFIGURED -> Notice(stringResource(Res.string.codeui_not_configured))
            s.sessions.isEmpty() && (s.loading || !s.loaded) -> Box(Modifier.fillMaxSize())
            s.sessions.isEmpty() && s.error -> Notice(stringResource(if (s.offline) Res.string.chat_offline_body else Res.string.chat_error_generic))
            s.sessions.isEmpty() -> Notice(stringResource(Res.string.codeui_empty))
            else -> LazyColumn(
                Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                item("h") { Overline(stringResource(Res.string.codeui_sessions), Modifier.padding(start = 4.dp, top = 4.dp, bottom = 2.dp)) }
                items(s.sessions, key = { it.id }) { row -> SessionRow(row) { controller.openSession(row.id) } }
            }
        }
    }
}

@Composable
private fun Notice(text: String) {
    Text(text, style = BrainType.body, color = BrainTheme.colors.t3, modifier = Modifier.padding(Space.xl))
}

@Composable
private fun SessionRow(s: CodeSession, onOpen: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(20.dp)
    val now = remember { kotlin.time.Clock.System.now().toEpochMilliseconds() }
    Column(
        Modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape).clickable(onClick = onOpen)
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(CodeRules.title(s), style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            if (CodeRules.isWork(s)) PanelMarker(stringResource(Res.string.codeui_work))
            StatusChip(s.status)
        }
        val (unit, n) = CodeRules.ago(s.updated, now)
        val ago = when (unit) {
            CodeRules.AgoUnit.NOW -> stringResource(Res.string.codeui_ago_now)
            CodeRules.AgoUnit.MIN -> stringResource(Res.string.codeui_ago_min, n)
            CodeRules.AgoUnit.HOUR -> stringResource(Res.string.codeui_ago_h, n)
            CodeRules.AgoUnit.DAY -> stringResource(Res.string.codeui_ago_d, n)
        }
        Text(
            listOfNotNull(s.path, s.branch, ago).joinToString(" · "), style = BrainType.mono.copy(fontSize = 11.5.sp), color = c.t3,
            maxLines = 1, overflow = TextOverflow.Ellipsis,
        )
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
        label, style = BrainType.mono.copy(fontSize = 10.5.sp, lineHeight = 18.sp), color = fg, maxLines = 1,
        modifier = Modifier.height(18.dp).clip(RoundedCornerShape(5.dp)).background(c.s2).padding(horizontal = 6.dp),
    )
}

/** A read-only summary of one session; the live view (stream, steps, approvals) comes next. */
@Composable
private fun CodeSessionSummary(controller: CodeController, id: String) {
    val c = BrainTheme.colors
    val load = rememberPanelLoad(id) { controller.session(id) }
    Column(Modifier.fillMaxSize().background(c.bg)) {
        PanelPageHeader(CodeRulesTitle(load), controller::closeSession)
        load.Body { s ->
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    StatusChip(s.status)
                    if (CodeRules.isWork(s)) PanelMarker(stringResource(Res.string.codeui_work))
                }
                Field(stringResource(Res.string.codeui_field_project), s.path)
                Field(stringResource(Res.string.codeui_field_branch), s.branch)
                Field(stringResource(Res.string.codeui_field_model), s.modelInfo?.label?.ifBlank { null } ?: s.model)
                Field(stringResource(Res.string.codeui_field_pr), s.prUrl)
                s.lastError?.let { Field(stringResource(Res.string.codeui_session_error), it.message.ifBlank { it.code }) }
                Field(stringResource(Res.string.codeui_last_message), s.lastText)
            }
        }
    }
}

@Composable
private fun CodeRulesTitle(load: io.github.enricof64.eri.chatui.panel.PanelLoader<CodeSession>): String =
    (load.state as? io.github.enricof64.eri.chatui.panel.PanelLoad.Ok)?.value?.let(CodeRules::title) ?: stringResource(Res.string.panel_nav_code)

@Composable
private fun Field(label: String, value: String?) {
    if (value.isNullOrBlank()) return
    val c = BrainTheme.colors
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Overline(label)
        Text(value, style = BrainType.body, color = c.t1)
    }
}
