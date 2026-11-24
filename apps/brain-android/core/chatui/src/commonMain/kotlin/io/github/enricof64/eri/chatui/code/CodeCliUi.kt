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
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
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
    val shape = RoundedCornerShape(20.dp)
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
            Text(label, style = BrainType.mono.copy(fontSize = 11.5.sp), color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(
                listOfNotNull(s.path?.takeIf { it.isNotBlank() }, codeAgoText(s.updated, now)).joinToString(" · "),
                style = BrainType.mono.copy(fontSize = 11.5.sp), color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

@Composable
private fun CliChip(text: String) {
    val c = BrainTheme.colors
    Text(
        text, style = BrainType.mono.copy(fontSize = 10.5.sp, lineHeight = 18.sp), color = c.lilac, maxLines = 1,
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
            Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp).clip(RoundedCornerShape(12.dp)).background(c.s1)
                .padding(horizontal = 12.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            QueriMascot(px = 1.dp)
            Column {
                Text(stringResource(Res.string.codecli_banner), style = BrainType.bodySmall, color = c.t1)
                Text(cliLabel(view.session), style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3)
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
    val mono = BrainType.mono.copy(fontSize = 12.sp, lineHeight = 17.sp)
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
        Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(c.s1).padding(horizontal = 12.dp, vertical = 10.dp),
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

/** The open mirrored session in the Code panel: header, banner, transcript; it polls only while this page is on screen and the app is in front. */
@Composable
internal fun CodeCliPage(controller: CodeController, view: CliView, foreground: Boolean) {
    val c = BrainTheme.colors
    DisposableEffect(foreground, view.session.id) {
        if (foreground) controller.attachCli()
        onDispose { controller.detachCli() }
    }
    var asking by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize().background(c.bg)) {
        PanelPageHeader(
            CodeRules.title(view.session), controller::closeCli, subtitle = stringResource(Res.string.codecli_title),
            action = { TextButton(onClick = { asking = true }, enabled = !view.deleting) { Text(stringResource(Res.string.codecli_delete), color = c.rose) } },
        )
        CliTranscript(view, onRetry = controller::retryCli, modifier = Modifier.weight(1f))
    }
    if (asking) CliDeleteDialog(onConfirm = { asking = false; controller.deleteCli() }, onDismiss = { asking = false })
}
