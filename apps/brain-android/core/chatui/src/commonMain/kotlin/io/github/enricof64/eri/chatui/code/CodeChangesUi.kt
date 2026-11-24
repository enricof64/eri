package io.github.enricof64.eri.chatui.code

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.TextButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.code.CodeApprovals
import io.github.enricof64.eri.chat.code.DiffFile
import io.github.enricof64.eri.chat.code.DiffKind
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * The «Changes» tab: what the agent changed against the session's base, file by file with +/- counts and the unified diff,
 * and under it «Keep», «Discard» and the draft PR / new repository (as on Android, SPEC 465): the same `finish` call, every
 * action behind a confirmation, the PR / publish waiting for the approval on the phone.
 */
@Composable
internal fun ChangesPane(controller: CodeController, o: OpenCode) {
    var confirm by remember(o.session.id) { mutableStateOf<String?>(null) }
    var pickForge by remember(o.session.id) { mutableStateOf<String?>(null) }
    var chosen by remember(o.session.id) { mutableStateOf<String?>(null) }
    Column(Modifier.fillMaxSize()) {
        Box(Modifier.weight(1f).fillMaxWidth()) { ChangesList(o) }
        CodeNoticeLine(controller)
        FinishBar(o, onKeep = { confirm = "keep" }, onDiscard = { confirm = "discard" }, onForge = { action ->
            val ts = o.targets(action)
            if (ts.size > 1) pickForge = action else { chosen = ts.singleOrNull()?.connection?.id; confirm = action }
        })
    }
    confirm?.let { action ->
        val title = stringResource(when (action) {
            "discard" -> Res.string.codeui_discard
            CodeApprovals.PR -> Res.string.codeui_pr
            CodeApprovals.PUBLISH -> Res.string.codeui_publish
            else -> Res.string.codeui_keep
        })
        val text = when (action) {
            "discard" -> stringResource(Res.string.codeui_discard_text)
            CodeApprovals.PR -> stringResource(Res.string.codeui_pr_text)
            CodeApprovals.PUBLISH -> stringResource(Res.string.codeui_publish_text, o.session.path ?: "")
            else -> stringResource(if (o.session.mode == "direct") Res.string.codeui_keep_direct_text else Res.string.codeui_keep_text)
        }
        AlertDialog(
            onDismissRequest = { confirm = null },
            title = { Text(title) },
            text = { Text(text) },
            confirmButton = {
                // «Discard» throws the work away: the confirm button is the only way through
                TextButton(onClick = {
                    confirm = null
                    controller.finish(action, if (action == CodeApprovals.PR || action == CodeApprovals.PUBLISH) chosen else null)
                }) { Text(stringResource(Res.string.codeui_confirm)) }
            },
            dismissButton = { TextButton(onClick = { confirm = null }) { Text(stringResource(Res.string.chat_cancel)) } },
        )
    }
    pickForge?.let { action ->
        AlertDialog(
            onDismissRequest = { pickForge = null },
            title = { Text(stringResource(Res.string.codeui_pr_pick_forge)) },
            text = {
                Column {
                    o.targets(action).forEach { t ->
                        val cn = t.connection
                        TextButton(onClick = { pickForge = null; chosen = cn.id; confirm = action }, modifier = Modifier.fillMaxWidth()) {
                            Text(forgeName(t.provider) + (cn.label.ifBlank { null }?.let { " · $it" } ?: "") + (cn.login?.let { " · $it" } ?: ""))
                        }
                    }
                }
            },
            confirmButton = {},
            dismissButton = { TextButton(onClick = { pickForge = null }) { Text(stringResource(Res.string.chat_cancel)) } },
        )
    }
}

private fun forgeName(id: String) = when (id) { "github" -> "GitHub"; "forgejo" -> "Forgejo"; else -> id }

@Composable
private fun FinishBar(o: OpenCode, onKeep: () -> Unit, onDiscard: () -> Unit, onForge: (String) -> Unit) {
    if (o.closed) return
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().background(c.bg).padding(horizontal = Space.md, vertical = Space.sm), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        val enabled = o.canFinish && o.busy == null && !o.prPending
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            BrainButton(stringResource(Res.string.codeui_keep), onClick = onKeep, enabled = enabled, height = 44.dp, modifier = Modifier.weight(1f))
            BrainButton(stringResource(Res.string.codeui_discard), onClick = onDiscard, enabled = enabled, filled = false, height = 44.dp, modifier = Modifier.weight(1f))
        }
        val action = o.forgeAction
        val offered = action != null && o.capabilities?.offers(o.session.mode, action) != false
        val forgeOk = offered && o.targets(action!!).isNotEmpty()
        if (action != null) {
            BrainButton(stringResource(if (action == CodeApprovals.PUBLISH) Res.string.codeui_publish else Res.string.codeui_pr),
                onClick = { onForge(action) }, enabled = enabled && forgeOk, filled = false, height = 44.dp, modifier = Modifier.fillMaxWidth())
        }
        val why = when {
            o.prPending -> stringResource(Res.string.codeui_pr_waiting)
            o.active -> stringResource(Res.string.codeui_finish_running)
            action == null -> stringResource(Res.string.codeui_pr_only_branch)
            o.capabilities != null && !forgeOk -> stringResource(Res.string.codeui_pr_no_forge)
            else -> null
        }
        why?.let { Text(it, style = BrainType.meta, color = c.t3) }
    }
}

@Composable
private fun ChangesList(o: OpenCode) {
    val c = BrainTheme.colors
    val d = o.diff
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(horizontal = Space.md, vertical = Space.sm), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item("head") {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                if (d.loaded && d.files.isNotEmpty()) Text(
                    stringResource(Res.string.codeui_diff_summary, d.files.size, d.files.sumOf { it.added }, d.files.sumOf { it.removed }),
                    style = BrainType.label, color = c.t2,
                )
                if (d.truncated) Text(stringResource(Res.string.codeui_diff_truncated), style = BrainType.bodySmall, color = c.amber)
                if (d.error) Text(stringResource(Res.string.codeui_diff_failed), style = BrainType.bodySmall, color = c.rose)
                if (d.loaded && !d.error && d.files.isEmpty()) Text(stringResource(Res.string.codeui_diff_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(vertical = Space.md))
            }
        }
        items(d.files, key = { "f-" + it.path }) { f -> DiffFileCard(f) }
    }
}

@Composable
private fun DiffFileCard(f: DiffFile) {
    val c = BrainTheme.colors
    var open by remember(f.path) { mutableStateOf(f.lines.size <= 80) }
    val statusColor = when (f.status) { "added" -> c.aqua; "deleted" -> c.rose; "renamed" -> c.lilac; else -> c.amber }
    val shape = RoundedCornerShape(12.dp)
    Column(Modifier.fillMaxWidth().clip(shape).border(BorderStroke(1.dp, c.line), shape)) {
        Row(
            Modifier.fillMaxWidth().background(c.s1).clickable { open = !open }.padding(horizontal = Space.md, vertical = Space.sm),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, tint = c.t2)
            Text(f.status.take(1).uppercase(), style = BrainType.mono, color = statusColor)
            Text(f.path, style = BrainType.mono.copy(fontSize = 12.sp), color = c.t1, maxLines = 1, overflow = TextOverflow.StartEllipsis, modifier = Modifier.weight(1f))
            Text("+${f.added}", style = BrainType.mono.copy(fontSize = 11.sp), color = c.aqua)
            Text("−${f.removed}", style = BrainType.mono.copy(fontSize = 11.sp), color = c.rose)
        }
        if (open) {
            if (f.binary) Text(stringResource(Res.string.codeui_diff_binary), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(Space.md))
            Column(Modifier.fillMaxWidth().background(Color(0xFF0E1013)).horizontalScroll(rememberScrollState())) {
                f.lines.forEach { l ->
                    val (bg, fg) = when (l.kind) {
                        DiffKind.ADD -> Color(0xFF12301F) to Color(0xFFB5F0C9)
                        DiffKind.DEL -> Color(0xFF3A1717) to Color(0xFFFFC2BD)
                        DiffKind.HUNK -> Color(0xFF1B2030) to c.lilac
                        DiffKind.META -> Color.Transparent to c.t3
                        DiffKind.CONTEXT -> Color.Transparent to c.t2
                    }
                    val sign = when (l.kind) { DiffKind.ADD -> "+"; DiffKind.DEL -> "-"; DiffKind.CONTEXT -> " "; else -> "" }
                    val no = (if (l.kind == DiffKind.DEL) l.oldNo else l.newNo)?.toString()?.padStart(4) ?: "    "
                    Text(
                        (if (l.kind == DiffKind.HUNK || l.kind == DiffKind.META) "" else "$no ") + sign + l.text,
                        style = BrainType.mono.copy(fontSize = 12.sp, lineHeight = 16.sp), color = fg, softWrap = false,
                        modifier = Modifier.background(bg).padding(horizontal = Space.sm).widthIn(min = 360.dp),
                    )
                }
                if (f.hidden > 0) Text(stringResource(Res.string.codeui_diff_hidden, f.hidden), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(Space.sm))
            }
        }
    }
}
