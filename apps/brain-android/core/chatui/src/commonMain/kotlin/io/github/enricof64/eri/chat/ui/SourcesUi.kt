// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.OpenInNew
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInParent
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.ChatSources
import io.github.enricof64.eri.chat.conversation.SourcePreview
import io.github.enricof64.eri.shared.history.ChatSource
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * «Fonti» under an answer (SPEC §37.1): one compact chip per source, in a row
 * that scrolls sideways. A letter badge stands for the site (no favicon
 * service: it would tell a third party which pages the user reads).
 */
@Composable
fun SourcesRow(sources: List<ChatSource>, onOpen: ((ChatSource) -> Unit)?) {
    if (sources.isEmpty()) return
    Column {
        io.github.enricof64.eri.ui.components.Overline(stringResource(Res.string.sources_label), Modifier.padding(bottom = 8.dp))
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            sources.forEach { s -> SourceChip(s, onOpen) }
        }
    }
}

@Composable
private fun SourceChip(s: ChatSource, onOpen: ((ChatSource) -> Unit)?) {
    val domain = ChatSources.domain(s)
    val title = ChatSources.shortTitle(s.title)
    val description = stringResource(Res.string.source_chip_description, s.n, domain, s.title)
    Row(
        Modifier.clip(CircleShape)
            .background(io.github.enricof64.eri.ui.theme.BrainTheme.colors.s2)
            .then(if (onOpen != null) Modifier.clickable(role = Role.Button) { onOpen(s) } else Modifier)
            .heightIn(min = 36.dp)
            .padding(start = 6.dp, end = 12.dp, top = 6.dp, bottom = 6.dp)
            .semantics { contentDescription = description },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(
            Modifier.size(22.dp).clip(CircleShape).background(io.github.enricof64.eri.ui.theme.BrainTheme.colors.s1),
            contentAlignment = Alignment.Center,
        ) {
            Text(ChatSources.badge(s), style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.SemiBold,
                color = if (s.isBrain) io.github.enricof64.eri.ui.theme.BrainTheme.colors.lilac else io.github.enricof64.eri.ui.theme.BrainTheme.colors.t2)
        }
        Spacer(Modifier.width(6.dp))
        Text("${s.n}", style = io.github.enricof64.eri.ui.theme.BrainType.mono, color = io.github.enricof64.eri.ui.theme.BrainTheme.colors.t3)
        Spacer(Modifier.width(4.dp))
        Text(domain, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurface,
            maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 120.dp))
        if (title.isNotEmpty() && title != domain) {
            Text(" · $title", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 200.dp))
        }
        // SPEC §156: the page of the passage, «p. 12»
        ChatSources.chipPage(s)?.let { pg ->
            Text(" · " + stringResource(Res.string.source_chip_page, pg), style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
        }
    }
}

/** A cited Brain document (SPEC §37.1): its title and text, with «Apri» when it has its own app. */
@Composable
fun SourcePreviewDialog(
    p: SourcePreview,
    onOpenLink: (String) -> Unit,
    onDismiss: () -> Unit,
    onOpenPdf: (() -> Unit)? = null,
    /** One line saying why something failed (the document or its PDF could not be opened); ERI Chat on iOS (SPEC 614). */
    notice: String? = null,
) {
    val scroll = rememberScrollState()
    var layout by remember { mutableStateOf<TextLayoutResult?>(null) }
    var textTop by remember { mutableStateOf(0) }
    val hit = p.hitStart in 0 until p.text.length && p.hitEnd > p.hitStart
    // SPEC §153.3: scrolled to the passage the answer used, a few lines above it
    LaunchedEffect(layout, p.hitStart) {
        val l = layout ?: return@LaunchedEffect
        if (!hit) return@LaunchedEffect
        val line = l.getLineForOffset(p.hitStart.coerceAtMost(p.text.length))
        scroll.scrollTo((textTop + l.getLineTop(line) - 48f).toInt().coerceAtLeast(0))
    }
    val mark = MaterialTheme.colorScheme.tertiaryContainer
    val shown = remember(p.text, p.hitStart, p.hitEnd, mark) {
        buildAnnotatedString {
            append(p.text)
            if (hit) addStyle(SpanStyle(background = mark), p.hitStart, p.hitEnd.coerceAtMost(p.text.length))
        }
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(p.title.ifBlank { ChatSources.domain(p.source) }, maxLines = 2, overflow = TextOverflow.Ellipsis) },
        text = {
            Column(Modifier.heightIn(max = 460.dp).verticalScroll(scroll)) {
                Text(ChatSources.domain(p.source), style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(bottom = Space.sm))
                notice?.let { n ->
                    Text(n, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(bottom = Space.sm))
                }
                if (hit || p.page != null) {
                    val where = listOfNotNull(
                        if (hit) stringResource(if (p.atQuote) Res.string.source_at_quote else Res.string.source_at_passage) else null,
                        p.page?.let { stringResource(Res.string.source_page, it) },
                    ).joinToString(" · ")
                    Text(where, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(bottom = Space.sm))
                }
                // SPEC §156: the original PDF, opened in the app at the page of the passage
                if (!p.loading && p.fileUrl != null && onOpenPdf != null) {
                    TextButton(onClick = onOpenPdf, modifier = Modifier.padding(bottom = Space.sm)) {
                        Text(p.page?.let { stringResource(Res.string.source_open_pdf_at, it) } ?: stringResource(Res.string.source_open_pdf))
                    }
                }
                when {
                    p.loading -> CircularProgressIndicator(Modifier.padding(Space.lg))
                    p.text.isNotBlank() -> SelectionContainer {
                        Text(shown, style = MaterialTheme.typography.bodySmall, onTextLayout = { layout = it },
                            modifier = Modifier.onGloballyPositioned { textTop = it.positionInParent().y.toInt() })
                    }
                    else -> Text(stringResource(Res.string.source_no_text), style = MaterialTheme.typography.bodyMedium)
                }
            }
        },
        confirmButton = {
            p.link?.let { link ->
                TextButton(onClick = { onOpenLink(link) }) {
                    Icon(Icons.AutoMirrored.Rounded.OpenInNew, null, Modifier.size(16.dp))
                    Spacer(Modifier.width(Space.xs))
                    Text(stringResource(Res.string.source_open))
                }
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.pf_close)) } },
    )
}
