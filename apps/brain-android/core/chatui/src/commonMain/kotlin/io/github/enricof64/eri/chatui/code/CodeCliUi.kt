// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import io.github.enricof64.eri.ui.theme.assistantLabel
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
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import kotlinx.coroutines.delay
import io.github.enricof64.eri.chat.ui.InlineApprovalCard
import io.github.enricof64.eri.chat.ui.codeModeLabel
import io.github.enricof64.eri.chat.ui.codeModeLabelHelp
import io.github.enricof64.eri.shared.history.CodeRemote
import io.github.enricof64.eri.shared.history.RemoteMachine
import io.github.enricof64.eri.shared.history.RemoteView
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.ui.QueriMascot
import io.github.enricof64.eri.chatui.panel.PanelPageHeader
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.CliBlock
import io.github.enricof64.eri.shared.history.CodeCli
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/*
 * The sessions of the `eri` CLI, mirrored read-only on the server (SPEC §495; §253 for the server side). Shared by Android and iOS:
 * the row of the Code list (QuERI + «ERI CLI · machine»), the transcript, and the delete confirmation. No composer, no approvals.
 */

/** «ERI CLI · machine» (without the machine when the server did not say). */
@Composable
fun cliLabel(s: CodeSession): String =
    CodeCli.machineOf(s)?.let { stringResource(Res.string.codecli_badge, it) } ?: stringResource(Res.string.codecli_badge_nomachine)

/** A row of the Code list for a mirrored terminal session, ordered with the others by date. */
@Composable
fun CliSessionRow(s: CodeSession, onOpen: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    val now = remember { kotlin.time.Clock.System.now().toEpochMilliseconds() }
    val label = cliLabel(s)
    Row(
        modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape).clickable(onClick = onOpen)
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        QueriMascot(px = 1.dp)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(CodeRules.title(s), style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                CliChip(stringResource(Res.string.codecli_terminal))
            }
            Text(label, style = BrainType.mono.copy(fontSize = BrainFontSize.s11_5), color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(
                listOfNotNull(s.path?.takeIf { it.isNotBlank() }, codeAgoText(s.updated, now)).joinToString(" · "),
                style = BrainType.mono.copy(fontSize = BrainFontSize.s11_5), color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

@Composable
internal fun CliChip(text: String) {
    val c = BrainTheme.colors
    Text(
        text, style = BrainType.mono.copy(fontSize = BrainFontSize.s11, lineHeight = 18.sp), color = c.lilac, maxLines = 1,
        modifier = Modifier.height(18.dp).clip(RoundedCornerShape(5.dp)).background(c.s2).padding(horizontal = 6.dp),
    )
}

/** «3 min ago» / «adesso», the same wording as the other rows. */
@Composable
internal fun codeAgoText(updated: Double, nowMillis: Long): String {
    val (unit, n) = CodeRules.ago(updated, nowMillis)
    return when (unit) {
        CodeRules.AgoUnit.NOW -> stringResource(Res.string.codeui_ago_now)
        CodeRules.AgoUnit.MIN -> stringResource(Res.string.codeui_ago_min, n)
        CodeRules.AgoUnit.HOUR -> stringResource(Res.string.codeui_ago_h, n)
        CodeRules.AgoUnit.DAY -> stringResource(Res.string.codeui_ago_d, n)
    }
}

/** The read-only viewer's body: the banner, then the transcript (oldest first, the view stays at the end as new events arrive). */
@Composable
fun CliTranscript(view: CliView, onRetry: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val blocks = remember(view.events) { CodeCli.blocks(view.events) }
    val state = rememberLazyListState()
    // follow the end only when the reader is already there (or this is the first fill)
    LaunchedEffect(blocks.size) {
        if (blocks.isEmpty()) return@LaunchedEffect
        val last = state.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: -1
        if (last < 0 || last >= state.layoutInfo.totalItemsCount - 3) state.scrollToItem(blocks.lastIndex + 1)
    }
    Column(modifier.fillMaxWidth().background(c.bg)) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp).clip(RoundedCornerShape(Radii.iconTile)).background(c.s1)
                .padding(horizontal = 12.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            QueriMascot(px = 1.dp)
            Column {
                Text(stringResource(Res.string.codecli_banner), style = BrainType.bodySmall, color = c.t1)
                Text(cliLabel(view.session), style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t3)
            }
        }
        Box(Modifier.weight(1f).fillMaxWidth()) {
            when {
                view.failed -> Column(Modifier.padding(Space.xl), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(stringResource(Res.string.codecli_error), style = BrainType.body, color = c.t2)
                    TextButton(onClick = onRetry) { Text(stringResource(Res.string.chat_retry), color = c.t1) }
                }
                blocks.isEmpty() && !view.loading -> Text(stringResource(Res.string.codecli_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(Space.xl))
                else -> LazyColumn(
                    Modifier.fillMaxSize(), state = state, contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 24.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    items(blocks, key = { it.seq }) { CliBlockRow(it) }
                    item("end") { Box(Modifier.height(1.dp)) }
                }
            }
        }
    }
}

@Composable
private fun CliBlockRow(b: CliBlock) {
    val c = BrainTheme.colors
    val mono = BrainType.mono.copy(fontSize = BrainFontSize.s12, lineHeight = 17.sp)
    when (b) {
        is CliBlock.Message -> CliCard(
            title = stringResource(if (b.user) Res.string.codecli_user else Res.string.codecli_assistant),
            body = b.text, bodyStyle = BrainType.body, tone = if (b.user) c.aqua else c.t2,
        )
        is CliBlock.ToolCall -> CliCard("${stringResource(Res.string.codecli_tool)} ${b.tool}", b.args, mono, c.t2)
        is CliBlock.ToolResult -> CliCard("${stringResource(Res.string.codecli_result)} ${b.tool}", b.text, mono, if (b.ok) c.t2 else c.rose)
        is CliBlock.Model -> if (b.model.isNotBlank()) Text(b.model, style = BrainType.meta.copy(fontStyle = FontStyle.Italic), color = c.t3)
        is CliBlock.Other -> Text(stringResource(Res.string.codecli_other, b.kind.ifBlank { "?" }), style = BrainType.meta, color = c.t3)
    }
}

@Composable
private fun CliCard(title: String, body: String, bodyStyle: androidx.compose.ui.text.TextStyle, tone: androidx.compose.ui.graphics.Color) {
    val c = BrainTheme.colors
    Column(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.iconTile)).background(c.s1).padding(horizontal = 12.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text(title, style = BrainType.meta, color = tone, maxLines = 1, overflow = TextOverflow.Ellipsis)
        if (body.isNotEmpty()) Text(body, style = bodyStyle, color = c.t1)
    }
}

/** «Delete from the server»: a confirmation, as on the web. */
@Composable
fun CliDeleteDialog(onConfirm: () -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.codecli_delete_title)) },
        text = { Text(stringResource(Res.string.codecli_confirm)) },
        confirmButton = { TextButton(onClick = onConfirm) { Text(stringResource(Res.string.codecli_delete)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.codecli_cancel)) } },
    )
}


// ── SPEC §771: driving the session from the phone ────────────────────────────

@Composable
private fun remoteStateText(state: String): String = stringResource(when (CodeRemote.stateOf(state)) {
    "running" -> Res.string.codecli_remote_state_running
    "waiting" -> Res.string.codecli_remote_state_waiting
    "idle" -> Res.string.codecli_remote_state_idle
    else -> Res.string.codecli_remote_state_offline
})

@Composable
private fun remoteStatusText(status: String?): String? = when (status) {
    "queued" -> stringResource(Res.string.codecli_remote_status_queued)
    "delivered" -> stringResource(Res.string.codecli_remote_status_delivered)
    "accepted" -> stringResource(Res.string.codecli_remote_status_accepted)
    "refused" -> stringResource(Res.string.codecli_remote_status_refused)
    "done" -> stringResource(Res.string.codecli_remote_status_done)
    "expired" -> stringResource(Res.string.codecli_remote_status_expired)
    else -> null
}

/**
 * Below the transcript: what the phone can do with the machine's session. Nothing at all when the server does not offer remote
 * control (the viewer stays as it was); a sentence when the machine cannot be driven now; the full set when it can: the state,
 * the approval cards ERI Code already has, ERI Code's four modes, Stop, the composer, «Scollega».
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun CliRemoteBar(
    remote: CliRemote,
    onSend: (String) -> Unit,
    onStop: () -> Unit,
    onMode: (String) -> Unit,
    onAnswer: (requestId: String, allow: Boolean, remember: Boolean) -> Unit,
    onDisconnect: () -> Unit,
    onTick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    if (remote.view == RemoteView.OFF) return
    val c = BrainTheme.colors
    val name = remote.machine?.name.orEmpty()
    if (remote.view != RemoteView.READY && remote.view != RemoteView.READ_ONLY) {
        Text(
            stringResource(when (remote.view) {
                RemoteView.OFFLINE -> Res.string.codecli_remote_off_offline
                RemoteView.NOT_LIVE -> Res.string.codecli_remote_off_notlive
                RemoteView.WATCH_ONLY -> Res.string.codecli_remote_off_watch
                else -> Res.string.codecli_remote_off_not_enabled
            }),
            style = BrainType.bodySmall, color = c.t3, modifier = modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp),
        )
        return
    }
    val driven = remote.view == RemoteView.READY
    var draft by remember { mutableStateOf("") }
    var pendingMode by remember { mutableStateOf<String?>(null) }
    var asking by remember { mutableStateOf(false) }
    // the countdown of the cards: once a second the requests past their time leave the list
    LaunchedEffect(remote.requests.isNotEmpty()) { while (remote.requests.isNotEmpty()) { delay(1_000); onTick() } }
    Column(modifier.fillMaxWidth().background(c.s1).padding(horizontal = 16.dp, vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (driven) CliChip(remoteStateText(remote.state))
            Text(
                if (driven) stringResource(Res.string.codecli_remote_banner, name) else stringResource(Res.string.codecli_remote_off_old),
                style = BrainType.bodySmall, color = c.t2, modifier = Modifier.weight(1f), maxLines = 3, overflow = TextOverflow.Ellipsis,
            )
        }
        if (driven) remote.requests.forEach { r ->
            val title = stringResource(Res.string.codecli_remote_asks, assistantLabel())
            val label = stringResource(Res.string.codecli_remote_allow_session)
            InlineApprovalCard(
                card = CodeRemote.toCard(r.request, r.receivedAt, title, label), sending = false, error = null,
                onDecide = { approve, remember -> onAnswer(r.request.id, approve, remember) },
            )
        }
        if (driven) {
            Text(stringResource(Res.string.codecli_remote_mode), style = BrainType.meta, color = c.t3)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                CodeRemote.MODES.forEach { m ->
                    FilterChip(
                        selected = remote.mode == m, enabled = !remote.sending,
                        onClick = { if (m != remote.mode) { if (CodeRemote.needsConfirm(m)) pendingMode = m else onMode(m) } },
                        label = { Text(codeModeLabel(m)) },
                    )
                }
            }
        }
        OutlinedTextField(
            value = draft, onValueChange = { draft = it.take(4000) }, modifier = Modifier.fillMaxWidth(), maxLines = 4,
            placeholder = { Text(stringResource(Res.string.codecli_remote_hint)) },
        )
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(enabled = draft.isNotBlank() && !remote.sending, onClick = { onSend(draft); draft = "" }) { Text(stringResource(Res.string.codecli_remote_send)) }
            if (driven) OutlinedButton(enabled = remote.canStop && !remote.sending, onClick = onStop) { Text(stringResource(Res.string.codecli_remote_stop)) }
            TextButton(onClick = { asking = true }) { Text(stringResource(Res.string.codecli_remote_disconnect), color = c.rose) }
            remoteStatusText(remote.lastStatus)?.let { Text(it, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis) }
        }
    }
    pendingMode?.let { m ->
        AlertDialog(
            onDismissRequest = { pendingMode = null },
            title = { Text(codeModeLabel(m)) },
            text = { Text(codeModeLabelHelp(m)) },
            confirmButton = { TextButton(onClick = { pendingMode = null; onMode(m) }) { Text(stringResource(Res.string.codecli_remote_mode_switch)) } },
            dismissButton = { TextButton(onClick = { pendingMode = null }) { Text(stringResource(Res.string.codecli_cancel)) } },
        )
    }
    if (asking) AlertDialog(
        onDismissRequest = { asking = false },
        title = { Text(stringResource(Res.string.codecli_remote_disconnect_title)) },
        text = { Text(stringResource(Res.string.codecli_remote_disconnect_body)) },
        confirmButton = { TextButton(onClick = { asking = false; onDisconnect() }) { Text(stringResource(Res.string.codecli_remote_disconnect)) } },
        dismissButton = { TextButton(onClick = { asking = false }) { Text(stringResource(Res.string.codecli_cancel)) } },
    )
}

/** The «Macchine» page: the machines that offer remote control, each with its state and «Scollega». */
@Composable
fun CliMachinesList(machines: List<RemoteMachine>, onDisconnect: (String) -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    var asking by remember { mutableStateOf<String?>(null) }
    if (machines.isEmpty()) {
        Text(stringResource(Res.string.codecli_machines_empty), style = BrainType.body, color = c.t3, modifier = modifier.padding(Space.xl))
    } else LazyColumn(modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        items(machines, key = { it.id }) { m ->
            val shape = RoundedCornerShape(Radii.tile)
            Row(
                Modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape).padding(horizontal = 16.dp, vertical = 14.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                QueriMascot(px = 1.dp)
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(m.name.ifBlank { m.id.take(8) }, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    CliChip(if (m.revoked || !m.armed) stringResource(Res.string.codecli_remote_state_offline) else remoteStateText(m.state))
                }
                if (!m.revoked && m.armed) TextButton(onClick = { asking = m.id }) { Text(stringResource(Res.string.codecli_remote_disconnect), color = c.rose) }
            }
        }
    }
    asking?.let { id ->
        AlertDialog(
            onDismissRequest = { asking = null },
            title = { Text(stringResource(Res.string.codecli_remote_disconnect_title)) },
            text = { Text(stringResource(Res.string.codecli_remote_disconnect_body)) },
            confirmButton = { TextButton(onClick = { asking = null; onDisconnect(id) }) { Text(stringResource(Res.string.codecli_remote_disconnect)) } },
            dismissButton = { TextButton(onClick = { asking = null }) { Text(stringResource(Res.string.codecli_cancel)) } },
        )
    }
}
