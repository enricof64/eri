// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import androidx.compose.foundation.layout.Column
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.AnnotatedString
import io.github.enricof64.eri.shared.text.parseWikiMarkdown
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme

/** Inline Markdown (nested bold/italic/code/links) as styled text: the same parser as everywhere else. */
fun inlineMarkdown(s: String, codeBg: Color = BrainColors.Surface3): AnnotatedString = chatInlineMarkdown(s, codeBg, BrainColors.Aqua)

/** The labels of the code blocks when the caller has none of its own (apps pass localised ones through [ChatMarkdown]). */
private val DefaultLabels = ChatMarkdownLabels(copyCode = "Copy code", copied = "Copied", code = "Code")

/**
 * A note, a wiki page or a project document as Markdown: the shared renderer of the whole app ([MarkdownBlocks]), with the
 * page conventions (front matter hidden, callouts, task lists, footnotes, scrolling tables, highlighted code).
 */
@Composable
fun MarkdownText(md: String, modifier: Modifier = Modifier, labels: ChatMarkdownLabels = DefaultLabels) {
    val blocks = remember(md) { parseWikiMarkdown(md) }
    // Outside a Surface the default content colour is black: headings and paragraphs vanished in dark mode (Note preview).
    CompositionLocalProvider(LocalContentColor provides BrainTheme.colors.t1) {
        MarkdownBlocks(blocks, labels, modifier)
    }
}
