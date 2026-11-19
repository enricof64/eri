package io.github.enricof64.eri.chatui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_sources
import io.github.enricof64.eri.chatui.resources.sources_chip_page
import io.github.enricof64.eri.shared.history.ChatSource
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * «Sources» under an answer (SPEC §37.1), as on Android: one compact chip per source in a row that scrolls sideways,
 * the number and a short title. A web source opens in the browser; a Brain document has no screen on iOS yet, so its chip is
 * only a label (or opens the document's own app link when there is one). No favicon service: it would tell a third party
 * which pages the person reads.
 */
@Composable
fun SourcesRow(sources: List<ChatSource>, modifier: Modifier = Modifier) {
    if (sources.isEmpty()) return
    val c = BrainTheme.colors
    val uri = LocalUriHandler.current
    // SPEC §400: a Brain document opens in the app's own sheet (text, and its PDF page) where the host provides one
    val opener = io.github.enricof64.eri.chatui.sources.LocalSourceOpener.current
    Column(modifier) {
        Text(stringResource(Res.string.chat_sources).uppercase(), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(bottom = Space.xs))
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            sources.forEach { s ->
                val target = sourceUrl(s)
                val viewer = opener != null && io.github.enricof64.eri.chat.conversation.ChatSources.action(s) is io.github.enricof64.eri.chat.conversation.SourceAction.OpenDocument
                Row(
                    Modifier.clip(CircleShape).background(c.s2)
                        .then(when {
                            viewer -> Modifier.clickable(role = Role.Button) { opener.open(s) }
                            target != null -> Modifier.clickable(role = Role.Button) { runCatching { uri.openUri(target) } }
                            else -> Modifier
                        })
                        .heightIn(min = 36.dp).padding(horizontal = 12.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Text("${s.n}", style = BrainType.meta, color = c.t3)
                    Text(sourceLabel(s), style = BrainType.bodySmall, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 180.dp))
                    // SPEC §156: the page of the passage, «p. 12»
                    io.github.enricof64.eri.chat.conversation.ChatSources.chipPage(s)?.let { pg ->
                        Text(stringResource(Res.string.sources_chip_page, pg), style = BrainType.meta, color = c.t3)
                    }
                }
            }
        }
    }
}

/** What a chip says: the title (shortened), else the domain. */
internal fun sourceLabel(s: ChatSource): String =
    s.title.trim().let { if (it.length > 40) it.take(39).trimEnd() + "…" else it }.ifEmpty { s.domain.orEmpty() }

/** Only an http(s) address is ever opened. */
internal fun sourceUrl(s: ChatSource): String? =
    listOfNotNull(s.url, s.link).firstOrNull { it.startsWith("https://") || it.startsWith("http://") }
