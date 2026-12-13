// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.finance

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.finance.SankeyLink
import io.github.enricof64.eri.finance.SankeyNode
import io.github.enricof64.eri.ui.components.ChartPalette
import io.github.enricof64.eri.ui.theme.BrainTheme

/**
 * The layout of the flow diagram (income → the pool → expenses, investments, savings), without any drawing so it can be tested: the
 * column of each node, its height (proportional to its value) and the bands between them. Heights depend only on the height of the
 * chart, so the layout is made once per data and per height; the widths are the drawing's business.
 */
internal object SankeyLayout {
    data class NodeBox(val id: String, val kind: String, val column: Int, val value: Double, val y: Float, val h: Float)

    /** [y0] is the top of the band where it leaves the source, [y1] where it enters the target; [thickness] is the same at both ends. */
    data class Band(val source: String, val target: String, val value: Double, val y0: Float, val y1: Float, val thickness: Float)

    data class Result(val columns: Int, val nodes: List<NodeBox>, val bands: List<Band>)

    /** Income and the deficit enter from the left, the pool is in the middle (when there is one), everything that leaves goes right. */
    fun columnOf(kind: String, hasHub: Boolean): Int = when (kind) {
        "income", "deficit" -> 0
        "hub" -> 1
        else -> if (hasHub) 2 else 1
    }

    fun compute(nodes: List<SankeyNode>, links: List<SankeyLink>, height: Float, gap: Float = 8f): Result {
        val byId = nodes.associateBy { it.id }
        val live = links.filter { it.value > 0.0 && it.source in byId && it.target in byId && it.source != it.target }
        val used = nodes.filter { n -> live.any { it.source == n.id || it.target == n.id } }
        if (used.isEmpty() || height <= 0f) return Result(0, emptyList(), emptyList())
        val hasHub = used.any { it.kind == "hub" }
        val columns = if (hasHub) 3 else 2
        val value = used.associate { n -> n.id to maxOf(live.filter { it.target == n.id }.sumOf { it.value }, live.filter { it.source == n.id }.sumOf { it.value }) }
        val byColumn = used.groupBy { columnOf(it.kind, hasHub) }
        // one scale for every column, the one that fits the fullest: the bands keep the same thickness from one end to the other
        val scale = byColumn.values.minOf { col ->
            val total = col.sumOf { value.getValue(it.id) }
            (height - gap * (col.size - 1)).coerceAtLeast(1f) / total.toFloat()
        }
        val boxes = LinkedHashMap<String, NodeBox>()
        for (column in byColumn.keys.sorted()) {
            val list = byColumn.getValue(column)
            val sorted = list.sortedByDescending { value.getValue(it.id) }
            val used0 = sorted.sumOf { (value.getValue(it.id) * scale) } + gap * (sorted.size - 1)
            var y = ((height - used0) / 2.0).toFloat().coerceAtLeast(0f)
            for (n in sorted) {
                val h = (value.getValue(n.id) * scale).toFloat()
                boxes[n.id] = NodeBox(n.id, n.kind, column, value.getValue(n.id), y, h)
                y += h + gap
            }
        }
        val outOffset = HashMap<String, Float>()
        val inOffset = HashMap<String, Float>()
        val bands = ArrayList<Band>()
        // the order of the bands inside a node follows the order of the nodes on the other side: no crossings for no reason
        for (l in live.sortedWith(compareBy({ boxes.getValue(it.source).y }, { boxes.getValue(it.target).y }))) {
            val s = boxes.getValue(l.source)
            val t = boxes.getValue(l.target)
            val thickness = (l.value * scale).toFloat()
            val y0 = s.y + (outOffset[l.source] ?: 0f)
            val y1 = t.y + (inOffset[l.target] ?: 0f)
            outOffset[l.source] = (outOffset[l.source] ?: 0f) + thickness
            inOffset[l.target] = (inOffset[l.target] ?: 0f) + thickness
            bands += Band(l.source, l.target, l.value, y0, y1, thickness)
        }
        return Result(columns, boxes.values.toList(), bands)
    }
}

/** The colour of a node: income and savings in aqua, the deficit in amber, investments in lilac, each expense its own from the palette. */
@Composable
private fun nodeColors(nodes: List<SankeyNode>): Map<String, Color> {
    val c = BrainTheme.colors
    var expenses = 0
    return nodes.associate { n ->
        n.id to when (n.kind) {
            "income", "savings" -> c.aqua
            "deficit" -> c.amber
            "invested" -> c.lilac
            "hub" -> c.t3
            else -> ChartPalette.colorAt(3 + expenses++)
        }
    }
}

/**
 * The flow diagram as bands. [label] writes the text next to a node (the left column's on its right edge, the right column's on its left
 * edge, in a margin kept free for it); the pool in the middle has none. The numbers are also in the table the screen puts under it.
 */
@Composable
internal fun SankeyChart(
    nodes: List<SankeyNode>,
    links: List<SankeyLink>,
    label: (SankeyNode) -> String,
    description: String,
    modifier: Modifier = Modifier,
    height: Dp = 280.dp,
) {
    val colors = nodeColors(nodes)
    val density = LocalDensity.current
    val heightPx = with(density) { height.toPx() }
    val gapPx = with(density) { 8.dp.toPx() }
    val layout = remember(nodes, links, heightPx) { SankeyLayout.compute(nodes, links, heightPx, gapPx) }
    val textMeasurer = rememberTextMeasurer()
    val ink = BrainTheme.colors.t2
    val byId = remember(nodes) { nodes.associateBy { it.id } }
    BoxWithConstraints(modifier.fillMaxWidth().height(height)) {
        val widthPx = with(density) { maxWidth.toPx() }
        Canvas(Modifier.fillMaxWidth().height(height).semantics { contentDescription = description }) {
            if (layout.nodes.isEmpty()) return@Canvas
            val barW = 10.dp.toPx()
            val margin = (widthPx * 0.30f).coerceAtMost(130.dp.toPx())
            val left = margin
            val right = widthPx - margin - barW
            val x = { column: Int -> if (layout.columns == 3) left + (right - left) * column / 2f else left + (right - left) * column }
            val boxById = layout.nodes.associateBy { it.id }
            for (b in layout.bands) {
                val s = boxById.getValue(b.source)
                val t = boxById.getValue(b.target)
                val x0 = x(s.column) + barW
                val x1 = x(t.column)
                val mid = (x0 + x1) / 2f
                val path = Path().apply {
                    moveTo(x0, b.y0)
                    cubicTo(mid, b.y0, mid, b.y1, x1, b.y1)
                    lineTo(x1, b.y1 + b.thickness)
                    cubicTo(mid, b.y1 + b.thickness, mid, b.y0 + b.thickness, x0, b.y0 + b.thickness)
                    close()
                }
                val tone = if (t.kind == "hub") colors[s.id] else colors[t.id]
                drawPath(path, (tone ?: ink).copy(alpha = 0.32f))
            }
            val style = TextStyle(color = ink, fontSize = 11.sp)
            for (n in layout.nodes) {
                val nx = x(n.column)
                drawRoundRect(colors[n.id] ?: ink, Offset(nx, n.y), Size(barW, n.h.coerceAtLeast(2f)), CornerRadius(3.dp.toPx()))
                val source = byId[n.id] ?: continue
                if (source.kind == "hub") continue
                val text = label(source)
                val room = margin - 8.dp.toPx()
                if (n.column == 0) {
                    val measured = textMeasurer.measure(text, style, maxLines = 1, overflow = TextOverflow.Ellipsis, constraints = androidx.compose.ui.unit.Constraints(maxWidth = room.toInt().coerceAtLeast(1)))
                    drawText(measured, topLeft = Offset(nx - 6.dp.toPx() - measured.size.width, n.y + (n.h - measured.size.height) / 2f))
                } else {
                    val measured = textMeasurer.measure(text, style, maxLines = 1, overflow = TextOverflow.Ellipsis, constraints = androidx.compose.ui.unit.Constraints(maxWidth = room.toInt().coerceAtLeast(1)))
                    drawText(measured, topLeft = Offset(nx + barW + 6.dp.toPx(), n.y + (n.h - measured.size.height) / 2f))
                }
            }
        }
    }
}
