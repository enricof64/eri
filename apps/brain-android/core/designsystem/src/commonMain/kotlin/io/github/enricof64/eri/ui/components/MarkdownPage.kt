// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.FormatListBulleted
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.text.MdBlock
import io.github.enricof64.eri.shared.text.MdOutline
import io.github.enricof64.eri.shared.text.parseWikiMarkdown
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch

/**
 * A page of Markdown as ONE scrolling screen: [header] (title, tags…), a compact «On this page» outline when the page has
 * three headings or more (a tap scrolls to the heading), the body, then [footer] (children, previous/next, backlinks…).
 * Shared by the native wiki and the SiYuan reader so both read the same way.
 */
@Composable
fun MarkdownPage(
    md: String,
    labels: ChatMarkdownLabels,
    outlineLabel: String,
    modifier: Modifier = Modifier,
    contentPadding: PaddingValues = PaddingValues(horizontal = Space.gutter, vertical = Space.lg),
    header: @Composable ColumnScope.() -> Unit = {},
    footer: @Composable ColumnScope.() -> Unit = {},
) {
    val sections = remember(md) { MdOutline.sections(parseWikiMarkdown(md)) }
    val items = remember(sections) { MdOutline.items(sections) }
    val scroll = rememberScrollState()
    val scope = rememberCoroutineScope()
    val tops = remember(md) { mutableStateMapOf<Int, Float>() }
    var origin by remember(md) { mutableStateOf(0f) }
    Column(
        modifier.verticalScroll(scroll).padding(contentPadding),
        verticalArrangement = Arrangement.spacedBy(Space.sm),
    ) {
        Box(Modifier.onGloballyPositioned { origin = it.positionInRoot().y })
        header()
        if (MdOutline.worthShowing(items)) {
            Outline(outlineLabel, items.map { it.level to it.title }) { i ->
                val y = tops[items[i].section] ?: return@Outline
                scope.launch { scroll.animateScrollTo((y - origin).toInt().coerceAtLeast(0)) }
            }
        }
        sections.forEachIndexed { i, sec ->
            val blocks: List<MdBlock> = listOfNotNull(sec.heading) + sec.blocks
            MarkdownBlocks(
                blocks, labels,
                Modifier.fillMaxWidth().onGloballyPositioned { tops[i] = it.positionInRoot().y },
            )
        }
        footer()
    }
}

@Composable
private fun Outline(label: String, entries: List<Pair<Int, String>>, onPick: (Int) -> Unit) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small).background(c.s2)) {
        Row(
            Modifier.fillMaxWidth().clickable { open = !open }.padding(horizontal = Space.md, vertical = Space.sm),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Rounded.FormatListBulleted, null, Modifier.size(18.dp), tint = c.t3)
            Text(label, style = MaterialTheme.typography.labelLarge, color = c.t2, modifier = Modifier.weight(1f).padding(start = Space.sm))
            Icon(if (open) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore, null, Modifier.size(20.dp), tint = c.t3)
        }
        if (open) {
            val minLevel = entries.minOf { it.first }
            entries.forEachIndexed { i, (level, title) ->
                Text(
                    title, style = MaterialTheme.typography.bodyMedium, color = c.t1, maxLines = 2,
                    modifier = Modifier.fillMaxWidth().clickable { onPick(i) }
                        .padding(start = Space.md + ((level - minLevel) * 14).dp, end = Space.md, top = 6.dp, bottom = 6.dp),
                )
            }
        }
    }
}
