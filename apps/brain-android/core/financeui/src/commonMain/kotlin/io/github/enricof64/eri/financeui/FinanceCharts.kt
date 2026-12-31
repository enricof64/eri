// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.MonthFlow
import io.github.enricof64.eri.ui.theme.BrainTheme

// Charts drawn with Canvas only (no chart dependency). Each one takes a text [summary] for screen readers and is always accompanied by a
// list of the same figures on its screen, so no information is carried by colour or by the picture alone.

/** A line with a soft fill under it: [values] oldest first; a single value draws a dot. */
@Composable
internal fun LineChart(values: List<Double>, summary: String, color: Color, modifier: Modifier = Modifier, height: Dp = 120.dp) {
    val hidden = LocalAmountsHidden.current
    val ratios = ChartMath.lineRatios(values, hidden)
    Canvas(modifier.fillMaxWidth().height(height).semantics { contentDescription = summary }) {
        if (ratios.isEmpty()) return@Canvas
        val pad = 4.dp.toPx()
        val w = size.width - 2 * pad
        val h = size.height - 2 * pad
        fun x(i: Int) = pad + if (ratios.size == 1) w / 2f else w * i / (ratios.size - 1)
        fun y(r: Float) = pad + h * (1f - r)
        if (ratios.size == 1 && !hidden) {
            drawCircle(color, 4.dp.toPx(), Offset(x(0), y(ratios[0])))
            return@Canvas
        }
        val line = Path().apply { ratios.forEachIndexed { i, r -> if (i == 0) moveTo(x(i), y(r)) else lineTo(x(i), y(r)) } }
        val fill = Path().apply {
            addPath(line)
            lineTo(x(ratios.lastIndex), size.height - pad)
            lineTo(x(0), size.height - pad)
            close()
        }
        if (hidden) {
            // amounts hidden: a flat dashed line, no fill and no end dot; the picture carries no figure and no trend
            drawPath(line, color, style = Stroke(width = 2.dp.toPx(), cap = StrokeCap.Round, pathEffect = PathEffect.dashPathEffect(floatArrayOf(10f, 10f))))
            return@Canvas
        }
        drawPath(fill, color.copy(alpha = 0.14f))
        drawPath(line, color, style = Stroke(width = 2.dp.toPx(), cap = StrokeCap.Round))
        drawCircle(color, 3.5.dp.toPx(), Offset(x(ratios.lastIndex), y(ratios.last())))
    }
}

/** Income and expenses side by side for each month, on one shared scale. */
@Composable
internal fun MonthBars(months: List<MonthFlow>, summary: String, incomeColor: Color, expenseColor: Color, modifier: Modifier = Modifier, height: Dp = 130.dp) {
    val hidden = LocalAmountsHidden.current
    val ceil = ChartMath.niceCeil(months.maxOfOrNull { maxOf(it.income, it.expenses) } ?: 0.0)
    val incomeH = ChartMath.barFractions(months.map { it.income }, ceil, hidden)
    val expenseH = ChartMath.barFractions(months.map { it.expenses }, ceil, hidden)
    Canvas(modifier.fillMaxWidth().height(height).semantics { contentDescription = summary }) {
        if (months.isEmpty()) return@Canvas
        val slot = size.width / months.size
        val bar = (slot * 0.32f).coerceAtMost(18.dp.toPx())
        val gap = 1.dp.toPx()
        months.forEachIndexed { i, m ->
            val cx = slot * i + slot / 2f
            val hIn = (size.height * incomeH[i]).coerceAtLeast(2.dp.toPx())
            val hOut = (size.height * expenseH[i]).coerceAtLeast(2.dp.toPx())
            drawRoundRect(incomeColor, Offset(cx - bar - gap, size.height - hIn), Size(bar, hIn), CornerRadius(3.dp.toPx()))
            drawRoundRect(expenseColor, Offset(cx + gap, size.height - hOut), Size(bar, hOut), CornerRadius(3.dp.toPx()))
        }
    }
}

/** A tiny trend line for a category (the last months); decorative, its figures are in the row text, so it is hidden from screen readers. */
@Composable
internal fun Sparkline(values: List<Double>, color: Color, modifier: Modifier = Modifier) {
    val ratios = ChartMath.lineRatios(values, LocalAmountsHidden.current)
    Canvas(modifier.clearAndSetSemantics { }) {
        if (ratios.size < 2) return@Canvas
        val pad = 2.dp.toPx()
        val w = size.width - 2 * pad
        val h = size.height - 2 * pad
        val path = Path().apply {
            ratios.forEachIndexed { i, r ->
                val px = pad + w * i / (ratios.size - 1)
                val py = pad + h * (1f - r)
                if (i == 0) moveTo(px, py) else lineTo(px, py)
            }
        }
        drawPath(path, color, style = Stroke(width = 1.5.dp.toPx(), cap = StrokeCap.Round))
    }
}

/** A horizontal share bar: [fraction] of the width filled. */
@Composable
internal fun ShareBar(fraction: Float, color: Color, modifier: Modifier = Modifier) {
    Box(modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(3.dp)).background(BrainTheme.colors.s3)) {
        Box(Modifier.fillMaxWidth(fraction.coerceIn(0f, 1f)).fillMaxHeight().clip(RoundedCornerShape(3.dp)).background(color))
    }
}

/** Reads [text] as one item for a screen reader (a row with its figures), instead of its parts one by one. */
internal fun Modifier.describe(text: String): Modifier = semantics(mergeDescendants = true) { contentDescription = text }
