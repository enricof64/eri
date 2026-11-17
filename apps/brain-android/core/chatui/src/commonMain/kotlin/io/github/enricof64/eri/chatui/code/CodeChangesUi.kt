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
import androidx.compose.material3.Icon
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
import io.github.enricof64.eri.chat.code.DiffFile
import io.github.enricof64.eri.chat.code.DiffKind
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * The «Changes» tab: what the agent changed against the session's base, file by file with +/- counts and the unified diff
 * (read-only: keep, discard and the pull request are not on this screen).
 */
@Composable
internal fun ChangesPane(controller: CodeController, o: OpenCode) {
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
        item("hint") { Text(stringResource(Res.string.codeui_readonly_hint), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(vertical = Space.sm)) }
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
