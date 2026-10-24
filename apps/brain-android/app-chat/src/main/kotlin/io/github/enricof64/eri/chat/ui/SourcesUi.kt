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
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.conversation.ChatSources
import io.github.enricof64.eri.chat.conversation.SourcePreview
import io.github.enricof64.eri.shared.history.ChatSource
import io.github.enricof64.eri.ui.theme.Space

/**
 * «Fonti» under an answer (SPEC §37.1): one compact chip per source, in a row
 * that scrolls sideways. A letter badge stands for the site (no favicon
 * service: it would tell a third party which pages the user reads).
 */
@Composable
fun SourcesRow(sources: List<ChatSource>, onOpen: ((ChatSource) -> Unit)?) {
    if (sources.isEmpty()) return
    Column {
        io.github.enricof64.eri.ui.components.Overline(stringResource(R.string.sources_label), Modifier.padding(bottom = 8.dp))
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            sources.forEach { s -> SourceChip(s, onOpen) }
        }
    }
}

@Composable
private fun SourceChip(s: ChatSource, onOpen: ((ChatSource) -> Unit)?) {
    val domain = ChatSources.domain(s)
    val title = ChatSources.shortTitle(s.title)
    val description = stringResource(R.string.source_chip_description, s.n, domain, s.title)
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
    }
}

/** A cited Brain document (SPEC §37.1): its title and text, with «Apri» when it has its own app. */
@Composable
fun SourcePreviewDialog(p: SourcePreview, onOpenLink: (String) -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(p.title.ifBlank { ChatSources.domain(p.source) }, maxLines = 2, overflow = TextOverflow.Ellipsis) },
        text = {
            Column(Modifier.heightIn(max = 460.dp).verticalScroll(rememberScrollState())) {
                Text(ChatSources.domain(p.source), style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(bottom = Space.sm))
                when {
                    p.loading -> CircularProgressIndicator(Modifier.padding(Space.lg))
                    p.text.isNotBlank() -> SelectionContainer { Text(p.text, style = MaterialTheme.typography.bodySmall) }
                    else -> Text(stringResource(R.string.source_no_text), style = MaterialTheme.typography.bodyMedium)
                }
            }
        },
        confirmButton = {
            p.link?.let { link ->
                TextButton(onClick = { onOpenLink(link) }) {
                    Icon(Icons.AutoMirrored.Rounded.OpenInNew, null, Modifier.size(16.dp))
                    Spacer(Modifier.width(Space.xs))
                    Text(stringResource(R.string.source_open))
                }
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.pf_close)) } },
    )
}
