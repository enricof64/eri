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
import androidx.compose.material.icons.rounded.CheckBox
import androidx.compose.material.icons.rounded.CheckBoxOutlineBlank
import androidx.compose.material.icons.rounded.Image
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.foundation.clickable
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
import io.github.enricof64.eri.shared.text.CodeHighlight
import io.github.enricof64.eri.shared.text.CodeKind
import io.github.enricof64.eri.shared.text.Inline
import io.github.enricof64.eri.shared.text.InlineMarkdown
import io.github.enricof64.eri.shared.text.MdBlock
import io.github.enricof64.eri.shared.text.parseChatMarkdown
import io.github.enricof64.eri.shared.text.parseWikiMarkdown
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay

/** Labels the chat Markdown needs (localised by the app). */
data class ChatMarkdownLabels(val copyCode: String, val copied: String, val code: String)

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
 * Inline Markdown of a message or a page: bold, italic, code, strikethrough and tappable links, NESTED (a bold that
 * holds code is bold with code in it, not literal backticks). With [cite], the citation tokens of [CitationMarkers.mark]
 * become number chips. Inline code is a quiet chip: [codeBg] should be a low-alpha tint of the text colour
 * ([inlineCodeBackground]), not a surface colour, so it reads in light and dark and never turns into a black box.
 */
fun chatInlineMarkdown(s: String, codeBg: Color, linkColor: Color, cite: CitationChipStyle? = null): AnnotatedString = buildAnnotatedString {
    val linkStyles = TextLinkStyles(SpanStyle(color = linkColor, textDecoration = TextDecoration.Underline))
    fun emit(nodes: List<Inline>) {
        for (n in nodes) when (n) {
            is Inline.Text -> appendCited(n.text, cite)
            is Inline.Strong -> withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { emit(n.children) }
            is Inline.Em -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { emit(n.children) }
            is Inline.Strike -> withStyle(SpanStyle(textDecoration = TextDecoration.LineThrough)) { emit(n.children) }
            is Inline.Code -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace, fontSize = 0.9.em, background = codeBg)) { append(n.text) }
            is Inline.Link -> if (isSafeLink(n.url)) withLink(LinkAnnotation.Url(n.url.trim(), linkStyles)) { emit(n.children) } else emit(n.children)
            is Inline.Image -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { append(n.alt) }
            is Inline.FootnoteRef -> withStyle(SpanStyle(color = linkColor, fontSize = 0.75.em, baselineShift = BaselineShift.Superscript)) { append(n.label) }
            Inline.Break -> append("\n")
        }
    }
    emit(InlineMarkdown.parse(s))
}

/** The background of an inline code chip: a faint tint of the text colour, so it works on any surface in light and dark. */
@Composable
fun inlineCodeBackground(): Color = BrainTheme.colors.t1.copy(alpha = if (BrainTheme.colors.isDark) 0.14f else 0.08f)

/**
 * How a Markdown image is drawn: the host (an app that can fetch the page's assets) provides it; without one an image is a
 * quiet row with its description, tappable when its address is a web link. A web link (http/https) never goes to the host:
 * it keeps the quiet row, so a page cannot make the app fetch an arbitrary address with the host's credentials.
 */
val LocalMarkdownImage = compositionLocalOf<(@Composable (url: String, alt: String) -> Unit)?> { null }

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
    /** A wiki page or a note: the page's conventions (kept line breaks, front matter hidden, callouts, footnotes). */
    page: Boolean = false,
) {
    val blocks = remember(md, citations, page) {
        val marked = CitationMarkers.mark(md, citations)
        if (page) parseWikiMarkdown(marked) else parseChatMarkdown(marked)
    }
    val cite = if (citations.isEmpty()) null else CitationChipStyle(
        color = MaterialTheme.colorScheme.onSecondaryContainer,
        background = MaterialTheme.colorScheme.secondaryContainer,
        onClick = onCitation,
    )
    MarkdownBlocks(blocks, labels, modifier, cite)
}

/** The blocks of [parseWikiMarkdown] / [parseChatMarkdown] as Compose: ONE renderer for chat, the wiki, notes and project docs. */
@Composable
fun MarkdownBlocks(blocks: List<MdBlock>, labels: ChatMarkdownLabels, modifier: Modifier = Modifier, cite: CitationChipStyle? = null) {
    val codeBg = inlineCodeBackground()
    val link = MaterialTheme.colorScheme.secondary
    val c = BrainTheme.colors
    Column(modifier, verticalArrangement = Arrangement.spacedBy(Space.sm)) {
        blocks.forEach { b ->
            when (b) {
                is MdBlock.Heading -> Text(
                    chatInlineMarkdown(b.text, codeBg, link, cite),
                    style = when (b.level) { 1 -> MaterialTheme.typography.titleLarge; 2 -> MaterialTheme.typography.titleMedium; else -> MaterialTheme.typography.titleSmall },
                    modifier = Modifier.padding(top = Space.xs),
                )
                is MdBlock.Para -> Text(chatInlineMarkdown(b.text, codeBg, link, cite), style = MaterialTheme.typography.bodyLarge)
                is MdBlock.Bullet -> Row(Modifier.padding(start = (b.depth * 16).dp), verticalAlignment = Alignment.Top) {
                    val n = b.ordered
                    val done = b.checked
                    when {
                        done != null -> Icon(
                            if (done) Icons.Rounded.CheckBox else Icons.Rounded.CheckBoxOutlineBlank, null,
                            Modifier.padding(end = 8.dp, top = 2.dp).size(20.dp), tint = if (done) c.aqua else c.t3,
                        )
                        n != null -> {
                            // numbered list (design system v1): 22 dp s2 circle, Mono number
                            Box(
                                Modifier.padding(top = 1.dp, end = 12.dp).size(22.dp).clip(androidx.compose.foundation.shape.CircleShape).background(c.s2),
                                contentAlignment = Alignment.Center,
                            ) { Text(n.trimEnd('.', ')'), style = BrainType.mono.copy(fontWeight = FontWeight.SemiBold, fontSize = BrainType.mono.fontSize * 0.96f), color = c.t1, maxLines = 1) }
                        }
                        else -> Text("•", style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.primary, modifier = Modifier.widthIn(min = 22.dp))
                    }
                    Text(
                        chatInlineMarkdown(b.text, codeBg, link, cite), style = MaterialTheme.typography.bodyLarge,
                        color = if (done == true) c.t2 else Color.Unspecified,
                    )
                }
                is MdBlock.Quote -> Row(Modifier.height(IntrinsicSize.Min)) {
                    Box(Modifier.width(3.dp).fillMaxHeight().background(BrainColors.Lilac))
                    Text(chatInlineMarkdown(b.text, codeBg, link, cite), style = MaterialTheme.typography.bodyMedium, fontStyle = FontStyle.Italic,
                        color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(start = Space.md))
                }
                is MdBlock.Callout -> CalloutBox(b, labels, codeBg, link, cite)
                is MdBlock.Image -> MarkdownImage(b.url, b.alt)
                is MdBlock.Footnotes -> Column(Modifier.padding(top = Space.sm), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    HorizontalDivider(color = c.line)
                    b.items.forEachIndexed { i, (label, text) ->
                        Row {
                            Text("${i + 1}.", style = MaterialTheme.typography.bodySmall, color = c.t3, modifier = Modifier.widthIn(min = 24.dp))
                            Text(chatInlineMarkdown(text.ifBlank { label }, codeBg, link, cite), style = MaterialTheme.typography.bodySmall, color = c.t2)
                        }
                    }
                }
                is MdBlock.Code -> CodeBlock(b.text, b.lang, labels)
                is MdBlock.Table -> MdTable(b, codeBg, link, cite)
                MdBlock.Rule -> HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            }
        }
    }
}

@Composable
private fun CalloutBox(b: MdBlock.Callout, labels: ChatMarkdownLabels, codeBg: Color, link: Color, cite: CitationChipStyle?) {
    val c = BrainTheme.colors
    val accent = when (b.kind) {
        "warning", "caution", "attention", "important" -> c.amber
        "danger", "error", "bug", "failure", "fail" -> c.rose
        "tip", "hint", "success", "check", "done" -> c.aqua
        "quote", "cite", "example" -> c.t3
        else -> c.lilac
    }
    val title = b.title.ifBlank { b.kind.replaceFirstChar { it.uppercase() } }
    val inner = remember(b.body) { parseWikiMarkdown(b.body) }
    Row(Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small).background(accent.copy(alpha = 0.10f)).height(IntrinsicSize.Min)) {
        Box(Modifier.width(3.dp).fillMaxHeight().background(accent))
        Column(Modifier.padding(Space.md), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
            Text(chatInlineMarkdown(title, codeBg, link, cite), style = MaterialTheme.typography.labelLarge, color = accent, fontWeight = FontWeight.SemiBold)
            if (inner.isNotEmpty()) MarkdownBlocks(inner, labels, cite = cite)
        }
    }
}

@Composable
private fun MarkdownImage(url: String, alt: String) {
    val loader = LocalMarkdownImage.current
    if (loader != null && !isSafeLink(url)) { loader(url, alt); return }
    val c = BrainTheme.colors
    val uri = LocalUriHandler.current
    val tappable = isSafeLink(url)
    Row(
        Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small).background(c.s2)
            .then(if (tappable) Modifier.clickable { runCatching { uri.openUri(url.trim()) } } else Modifier).padding(Space.md),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Rounded.Image, null, Modifier.size(20.dp), tint = c.t3)
        Spacer(Modifier.width(Space.sm))
        Text(alt.ifBlank { url.substringAfterLast('/') }, style = MaterialTheme.typography.bodyMedium, color = c.t2, maxLines = 2)
    }
}

/** The code with its tokens coloured from the palette (no tokens, one plain run). */
fun highlightedCode(code: String, lang: String?, c: io.github.enricof64.eri.ui.theme.BrainPalette): AnnotatedString = buildAnnotatedString {
    append(code)
    for (t in CodeHighlight.tokens(code, lang)) {
        val style = when (t.kind) {
            CodeKind.Keyword -> SpanStyle(color = c.lilac)
            CodeKind.Str -> SpanStyle(color = c.aqua)
            CodeKind.Number -> SpanStyle(color = c.amber)
            CodeKind.Type -> SpanStyle(color = c.amber)
            CodeKind.Property -> SpanStyle(color = c.rose)
            CodeKind.Tag -> SpanStyle(color = c.lilac)
            CodeKind.Operator -> SpanStyle(color = c.amber)
            CodeKind.Heading -> SpanStyle(color = c.lilac, fontWeight = FontWeight.SemiBold)
            CodeKind.Comment -> SpanStyle(color = c.t3, fontStyle = FontStyle.Italic)
        }
        addStyle(style, t.start.coerceIn(0, code.length), t.end.coerceIn(0, code.length))
    }
}

@Composable
private fun CodeBlock(code: String, lang: String?, labels: ChatMarkdownLabels) {
    @Suppress("DEPRECATION") // LocalClipboard is suspend-only; the synchronous manager is fine for plain text
    val clipboard = LocalClipboardManager.current
    var copied by remember { mutableStateOf(false) }
    LaunchedEffect(copied) { if (copied) { delay(1500); copied = false } }
    val c = BrainTheme.colors
    val shape = MaterialTheme.shapes.small
    val text = remember(code, lang, c) { highlightedCode(code, lang, c) }
    Column(Modifier.fillMaxWidth().clip(shape).background(c.s2).border(1.dp, c.line2, shape)) {
        Row(Modifier.fillMaxWidth().background(c.s3.copy(alpha = 0.6f)).padding(start = Space.md), verticalAlignment = Alignment.CenterVertically) {
            Text(lang ?: labels.code, style = MaterialTheme.typography.labelMedium, color = c.t2, modifier = Modifier.weight(1f))
            if (copied) Text(labels.copied, style = MaterialTheme.typography.labelSmall, color = c.aqua)
            IconButton(onClick = { clipboard.setText(AnnotatedString(code)); copied = true }) {
                Icon(if (copied) Icons.Rounded.Check else Icons.Rounded.ContentCopy, labels.copyCode, Modifier.size(18.dp), tint = c.t2)
            }
        }
        SelectionContainer {
            val codeScroll = rememberScrollState()
            Box(Modifier.fillMaxWidth().endFade(codeScroll, c.s2).horizontalScroll(codeScroll).padding(Space.md)) {
                Text(text, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace, color = c.t1, softWrap = false)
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
