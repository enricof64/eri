// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.BaselineShift
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import io.github.enricof64.eri.shared.text.CitationMarkers
import io.github.enricof64.eri.shared.text.MdBlock
import io.github.enricof64.eri.shared.text.parseChatMarkdown
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay

/** Labels the chat Markdown needs (localised by the app). */
data class ChatMarkdownLabels(val copyCode: String, val copied: String, val code: String)

private val chatInline = Regex(
    """\*\*(.+?)\*\*|__(.+?)__|(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*|`([^`]+)`|!\[[^\]]*]\([^)]*\)|\[([^\]]+)]\(([^)\s]+)[^)]*\)|(https?://[^\s<>()\[\]\uE000]+[^\s<>()\[\].,;:!?'"\uE000])|~~(.+?)~~""",
)

/** Only these schemes become tappable links (no `javascript:`, `intent:`, `file:`). */
fun isSafeLink(url: String): Boolean {
    val u = url.trim().lowercase()
    return u.startsWith("https://") || u.startsWith("http://") || u.startsWith("mailto:")
}

/**
 * How the inline citation markers of an answer look and what a tap does
 * (SPEC §37.1): `[n]` becomes a small raised number chip. [onClick] null = not tappable.
 */
class CitationChipStyle(val color: Color, val background: Color, val onClick: ((Int) -> Unit)? = null)

/**
 * Inline Markdown of a chat message: bold, italic, code, strikethrough and tappable links.
 * With [cite], the citation tokens of [CitationMarkers.mark] become number chips.
 */
fun chatInlineMarkdown(s: String, codeBg: Color, linkColor: Color, cite: CitationChipStyle? = null): AnnotatedString = buildAnnotatedString {
    val linkStyles = TextLinkStyles(SpanStyle(color = linkColor, textDecoration = TextDecoration.Underline))
    var last = 0
    for (m in chatInline.findAll(s)) {
        appendCited(s.substring(last, m.range.first), cite)
        val g = m.groupValues
        when {
            g[1].isNotEmpty() -> withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { appendCited(g[1], cite) }
            g[2].isNotEmpty() -> withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { appendCited(g[2], cite) }
            g[3].isNotEmpty() -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { appendCited(g[3], cite) }
            g[4].isNotEmpty() -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace, background = codeBg)) { append(g[4]) }
            g[5].isNotEmpty() -> if (isSafeLink(g[6])) withLink(LinkAnnotation.Url(g[6].trim(), linkStyles)) { append(g[5]) } else appendCited(g[5], cite)
            g[7].isNotEmpty() -> withLink(LinkAnnotation.Url(g[7], linkStyles)) { append(g[7]) }
            g[8].isNotEmpty() -> withStyle(SpanStyle(textDecoration = TextDecoration.LineThrough)) { appendCited(g[8], cite) }
            else -> Unit // images are dropped
        }
        last = m.range.last + 1
    }
    appendCited(s.substring(last), cite)
}

/** [s] with its citation tokens drawn as raised number chips (plain `[n]` without a [cite] style). */
private fun AnnotatedString.Builder.appendCited(s: String, cite: CitationChipStyle?) {
    if (CitationMarkers.START !in s) { append(s); return }
    for (p in CitationMarkers.pieces(s)) {
        when (p) {
            is CitationMarkers.Piece.Text -> append(p.text)
            is CitationMarkers.Piece.Cite -> {
                if (cite == null) { append("[${p.n}]"); continue }
                val chip = SpanStyle(
                    color = cite.color, background = cite.background, fontSize = 0.72.em,
                    fontWeight = FontWeight.SemiBold, baselineShift = BaselineShift(0.3f),
                )
                // thin no-break spaces: a little padding inside the chip's background
                val label = "\u202F${p.n}\u202F"
                val click = cite.onClick
                if (click != null) {
                    withLink(LinkAnnotation.Clickable("cite:${p.n}", TextLinkStyles(chip)) { click(p.n) }) { append(label) }
                } else withStyle(chip) { append(label) }
            }
        }
    }
}

/**
 * Markdown of a chat answer: paragraphs, headings, lists, quotes, code blocks
 * with a copy button, real tables (scrolling sideways) and tappable links.
 * Re-parsed only when the text changes, so streaming stays cheap.
 */
@Composable
fun ChatMarkdown(
    md: String,
    labels: ChatMarkdownLabels,
    modifier: Modifier = Modifier,
    /** Source numbers of the answer (SPEC §37.1): their `[n]` outside code become chips; others stay text. */
    citations: Set<Int> = emptySet(),
    /** Tap on a citation chip; null = not tappable. */
    onCitation: ((Int) -> Unit)? = null,
) {
    val blocks = remember(md, citations) { parseChatMarkdown(CitationMarkers.mark(md, citations)) }
    val codeBg = MaterialTheme.colorScheme.surfaceContainerHighest
    val link = MaterialTheme.colorScheme.secondary
    val cite = if (citations.isEmpty()) null else CitationChipStyle(
        color = MaterialTheme.colorScheme.onSecondaryContainer,
        background = MaterialTheme.colorScheme.secondaryContainer,
        onClick = onCitation,
    )
    Column(modifier, verticalArrangement = Arrangement.spacedBy(Space.sm)) {
        blocks.forEach { b ->
            when (b) {
                is MdBlock.Heading -> Text(
                    chatInlineMarkdown(b.text, codeBg, link, cite),
                    style = when (b.level) { 1 -> MaterialTheme.typography.titleLarge; 2 -> MaterialTheme.typography.titleMedium; else -> MaterialTheme.typography.titleSmall },
                    modifier = Modifier.padding(top = Space.xs),
                )
                is MdBlock.Para -> Text(chatInlineMarkdown(b.text, codeBg, link, cite), style = MaterialTheme.typography.bodyLarge)
                is MdBlock.Bullet -> Row(Modifier.padding(start = (b.depth * 16).dp)) {
                    val n = b.ordered
                    if (n != null) {
                        // numbered list (design system v1): 22 dp s2 circle, Mono number
                        Box(
                            Modifier.padding(top = 1.dp, end = 12.dp).size(22.dp).clip(androidx.compose.foundation.shape.CircleShape)
                                .background(BrainTheme.colors.s2),
                            contentAlignment = Alignment.Center,
                        ) { Text(n.trimEnd('.', ')'), style = BrainType.mono.copy(fontWeight = FontWeight.SemiBold, fontSize = BrainType.mono.fontSize * 0.96f), color = BrainTheme.colors.t1, maxLines = 1) }
                    } else {
                        Text("•", style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.primary, modifier = Modifier.widthIn(min = 22.dp))
                    }
                    Text(chatInlineMarkdown(b.text, codeBg, link, cite), style = MaterialTheme.typography.bodyLarge)
                }
                is MdBlock.Quote -> Row(Modifier.height(IntrinsicSize.Min)) {
                    Box(Modifier.width(3.dp).fillMaxHeight().background(BrainColors.Lilac))
                    Text(chatInlineMarkdown(b.text, codeBg, link, cite), style = MaterialTheme.typography.bodyMedium, fontStyle = FontStyle.Italic,
                        color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(start = Space.md))
                }
                is MdBlock.Code -> CodeBlock(b.text, b.lang, labels)
                is MdBlock.Table -> MdTable(b, codeBg, link, cite)
                MdBlock.Rule -> HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            }
        }
    }
}

@Composable
private fun CodeBlock(code: String, lang: String?, labels: ChatMarkdownLabels) {
    @Suppress("DEPRECATION") // LocalClipboard is suspend-only; the synchronous manager is fine for plain text
    val clipboard = LocalClipboardManager.current
    var copied by remember { mutableStateOf(false) }
    LaunchedEffect(copied) { if (copied) { delay(1500); copied = false } }
    Column(
        Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small)
            .background(MaterialTheme.colorScheme.surfaceContainerHigh)
            .border(1.dp, MaterialTheme.colorScheme.outlineVariant, MaterialTheme.shapes.small),
    ) {
        Row(
            Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.surfaceContainerHighest).padding(start = Space.md),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(lang ?: labels.code, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
            if (copied) Text(labels.copied, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.secondary)
            IconButton(onClick = { clipboard.setText(AnnotatedString(code)); copied = true }) {
                Icon(if (copied) Icons.Rounded.Check else Icons.Rounded.ContentCopy, labels.copyCode, Modifier.size(18.dp))
            }
        }
        SelectionContainer {
            val codeScroll = rememberScrollState()
            Box(Modifier.fillMaxWidth().endFade(codeScroll, MaterialTheme.colorScheme.surfaceContainerHigh).horizontalScroll(codeScroll).padding(Space.md)) {
                Text(code, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace)
            }
        }
    }
}

@Composable
private fun MdTable(t: MdBlock.Table, codeBg: Color, link: Color, cite: CitationChipStyle?) {
    val outline = MaterialTheme.colorScheme.outlineVariant
    val scroll = rememberScrollState()
    Box(
        Modifier.clip(MaterialTheme.shapes.small).border(1.dp, outline, MaterialTheme.shapes.small)
            .endFade(scroll, BrainTheme.colors.bg)
            .horizontalScroll(scroll),
    ) {
        // Same width for every cell of a column, from its MEASURED widest cell on one line (not a
        // chars-times-constant guess: the real font is wider than the guess, which broke words in
        // the middle). A column wider than the cap wraps between words.
        val measurer = rememberTextMeasurer()
        val density = LocalDensity.current
        val headStyle = MaterialTheme.typography.labelLarge
        val bodyStyle = MaterialTheme.typography.bodyMedium
        val pad = Space.md * 2 + 1.dp
        val widths = remember(t, density, headStyle, bodyStyle) {
            val rows = listOf(t.header) + t.rows
            t.header.indices.map { col ->
                val px = rows.mapIndexed { r, cells ->
                    val text = cells.getOrNull(col).orEmpty()
                    measurer.measure(
                        chatInlineMarkdown(text, codeBg, link, cite),
                        style = if (r == 0) headStyle else bodyStyle,
                        softWrap = false, maxLines = 1,
                    ).size.width
                }.maxOrNull() ?: 0
                (with(density) { px.toDp() } + pad).coerceIn(72.dp, 280.dp)
            }
        }
        Column(Modifier.width(IntrinsicSize.Max)) {
            TableRow(t.header, widths, header = true, codeBg, link, cite)
            t.rows.forEach { r ->
                HorizontalDivider(color = outline)
                TableRow(r, widths, header = false, codeBg, link, cite)
            }
        }
    }
}

@Composable
private fun TableRow(cells: List<String>, widths: List<androidx.compose.ui.unit.Dp>, header: Boolean, codeBg: Color, link: Color,
                     cite: CitationChipStyle?) {
    Row(
        Modifier.fillMaxWidth().height(IntrinsicSize.Min)
            .background(if (header) MaterialTheme.colorScheme.surfaceContainerHigh else Color.Transparent),
    ) {
        cells.forEachIndexed { i, c ->
            if (i > 0) Spacer(Modifier.width(1.dp).fillMaxHeight().background(MaterialTheme.colorScheme.outlineVariant))
            Text(
                chatInlineMarkdown(c, codeBg, link, cite),
                style = if (header) MaterialTheme.typography.labelLarge else MaterialTheme.typography.bodyMedium,
                modifier = Modifier.width(widths.getOrElse(i) { 120.dp }).padding(horizontal = Space.md, vertical = Space.sm),
            )
        }
    }
}

/** A soft fade on the right edge while there is more to scroll to: the hint that a wide table or code block moves sideways. */
private fun Modifier.endFade(scroll: ScrollState, color: Color): Modifier = drawWithContent {
    drawContent()
    if (scroll.canScrollForward) {
        val w = 28.dp.toPx()
        drawRect(
            brush = Brush.horizontalGradient(listOf(color.copy(alpha = 0f), color.copy(alpha = 0.92f)), startX = size.width - w, endX = size.width),
            topLeft = Offset(size.width - w, 0f), size = Size(w, size.height),
        )
    }
}
