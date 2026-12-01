// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.shared.text.MdBlock
import io.github.enricof64.eri.shared.text.parseMarkdown

private val inline = Regex("""\*\*(.+?)\*\*|__(.+?)__|\*(.+?)\*|`([^`]+)`|!\[[^\]]*]\([^)]*\)|\[([^\]]+)]\([^)]*\)""")

/** Grassetto, corsivo, codice e link (resta il testo); le immagini si tolgono. */
fun inlineMarkdown(s: String, codeBg: androidx.compose.ui.graphics.Color = BrainColors.Surface3): AnnotatedString = buildAnnotatedString {
    var last = 0
    for (m in inline.findAll(s)) {
        append(s.substring(last, m.range.first))
        val g = m.groupValues
        when {
            g[1].isNotEmpty() -> withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { append(g[1]) }
            g[2].isNotEmpty() -> withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { append(g[2]) }
            g[3].isNotEmpty() -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { append(g[3]) }
            g[4].isNotEmpty() -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace, background = codeBg)) { append(g[4]) }
            g[5].isNotEmpty() -> withStyle(SpanStyle(color = BrainColors.Aqua)) { append(g[5]) }
            else -> Unit
        }
        last = m.range.last + 1
    }
    append(s.substring(last))
}

@Composable
fun MarkdownText(md: String, modifier: Modifier = Modifier) {
    val blocks = remember(md) { parseMarkdown(md) }
    // Outside a Surface the default content colour is black: headings and paragraphs vanished in dark mode (Note preview).
    CompositionLocalProvider(LocalContentColor provides BrainTheme.colors.t1) {
    Column(modifier, verticalArrangement = Arrangement.spacedBy(Space.sm)) {
        blocks.forEach { b ->
            when (b) {
                is MdBlock.Heading -> Text(
                    inlineMarkdown(b.text),
                    style = when (b.level) { 1 -> MaterialTheme.typography.headlineSmall; 2 -> MaterialTheme.typography.titleLarge; else -> MaterialTheme.typography.titleMedium },
                    modifier = Modifier.padding(top = if (b.level <= 2) Space.md else Space.sm),
                )
                is MdBlock.Para -> Text(inlineMarkdown(b.text), style = MaterialTheme.typography.bodyLarge)
                is MdBlock.Bullet -> Row(Modifier.padding(start = (b.depth * 16).dp)) {
                    Text(b.ordered ?: "•", style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.primary, modifier = Modifier.width(24.dp))
                    Text(inlineMarkdown(b.text), style = MaterialTheme.typography.bodyLarge)
                }
                is MdBlock.Quote -> Row(Modifier.height(IntrinsicSize.Min)) {
                    Box(Modifier.width(3.dp).fillMaxHeight().background(BrainColors.Lilac))
                    Text(inlineMarkdown(b.text), style = MaterialTheme.typography.bodyMedium, fontStyle = FontStyle.Italic,
                        color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(start = Space.md))
                }
                is MdBlock.Code -> Box(
                    Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small).background(MaterialTheme.colorScheme.surfaceContainerHigh)
                        .horizontalScroll(rememberScrollState()).padding(Space.md),
                ) { Text(b.text, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace) }
                // only parseMarkdown(tables = true) makes these (chat); shown as plain rows here
                is MdBlock.Table -> Box(
                    Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small).background(MaterialTheme.colorScheme.surfaceContainerHigh)
                        .horizontalScroll(rememberScrollState()).padding(Space.md),
                ) {
                    Text((listOf(b.header) + b.rows).joinToString("\n") { it.joinToString(" | ") },
                        style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace)
                }
                MdBlock.Rule -> androidx.compose.material3.HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            }
        }
    }
    }
}
