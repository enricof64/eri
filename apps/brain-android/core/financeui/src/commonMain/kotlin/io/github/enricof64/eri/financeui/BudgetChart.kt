// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.ForecastPoint
import io.github.enricof64.eri.finance.centsToUnits
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/**
 * The projected cash: the median as a thick SOLID line, the 10 to 90 range as a filled band with DASHED edges, the lowest day as a ring with a dotted drop line, and a dashed
 * line at zero when the range crosses it. Nothing relies on hue: line weight, dash pattern and shape tell the parts apart, and the same figures are in the text under the
 * chart and in its table alternative. [band] false draws the median only (the server sent a single deterministic line).
 */
@Composable
internal fun ForecastChart(
    series: List<ForecastPoint>,
    lowestDate: String?,
    band: Boolean,
    summary: String,
    cur: String,
    style: NumberStyle,
    modifier: Modifier = Modifier,
    height: Dp = 170.dp,
) {
    val c = BrainTheme.colors
    val hidden = LocalAmountsHidden.current
    val scale = BudgetMath.scale(series)
    val median: Color = c.t1
    val bandColor: Color = c.amber
    val grid: Color = c.line
    val zeroColor: Color = c.t3
    val ringFill: Color = c.s1
    Box(modifier.fillMaxWidth().height(height).semantics { contentDescription = summary }) {
        Canvas(Modifier.fillMaxWidth().height(height)) {
            if (series.size < 2) return@Canvas
            val padX = 6.dp.toPx()
            val padY = 8.dp.toPx()
            val w = size.width - 2 * padX
            val h = size.height - 2 * padY
            fun x(i: Int) = padX + w * BudgetMath.xRatio(i, series.size)
            fun y(v: Long) = padY + h * (1f - scale.ratio(v))
            for (g in 0..3) drawLine(grid, Offset(padX, padY + h * g / 3f), Offset(padX + w, padY + h * g / 3f), 1.dp.toPx())
            if (hidden) {
                // amounts hidden: the grid and one flat dashed line; no range, no lowest day, no zero line (each would show a figure's size)
                drawLine(median, Offset(padX, padY + h / 2f), Offset(padX + w, padY + h / 2f), 3.dp.toPx(), cap = StrokeCap.Round, pathEffect = PathEffect.dashPathEffect(floatArrayOf(14f, 12f)))
                return@Canvas
            }
            if (scale.lo < 0 && scale.hi > 0) {
                drawLine(zeroColor, Offset(padX, y(0)), Offset(padX + w, y(0)), 1.5.dp.toPx(), pathEffect = PathEffect.dashPathEffect(floatArrayOf(10f, 8f)))
            }
            if (band) {
                val area = Path().apply {
                    series.forEachIndexed { i, p -> if (i == 0) moveTo(x(i), y(p.highCents)) else lineTo(x(i), y(p.highCents)) }
                    for (i in series.indices.reversed()) lineTo(x(i), y(series[i].lowCents))
                    close()
                }
                drawPath(area, bandColor.copy(alpha = 0.22f))
                val dash = PathEffect.dashPathEffect(floatArrayOf(14f, 10f))
                val up = Path().apply { series.forEachIndexed { i, p -> if (i == 0) moveTo(x(i), y(p.highCents)) else lineTo(x(i), y(p.highCents)) } }
                val down = Path().apply { series.forEachIndexed { i, p -> if (i == 0) moveTo(x(i), y(p.lowCents)) else lineTo(x(i), y(p.lowCents)) } }
                drawPath(up, bandColor, style = Stroke(1.5.dp.toPx(), pathEffect = dash))
                drawPath(down, bandColor, style = Stroke(1.5.dp.toPx(), pathEffect = dash))
            }
            val line = Path().apply { series.forEachIndexed { i, p -> if (i == 0) moveTo(x(i), y(p.expectedCents)) else lineTo(x(i), y(p.expectedCents)) } }
            drawPath(line, median, style = Stroke(3.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round))
            val li = series.indexOfFirst { it.date == lowestDate }
            if (li >= 0) {
                val cx = x(li)
                val cy = y(series[li].expectedCents)
                drawLine(median, Offset(cx, cy), Offset(cx, padY + h), 1.5.dp.toPx(), pathEffect = PathEffect.dashPathEffect(floatArrayOf(3f, 6f)))
                drawCircle(ringFill, 7.dp.toPx(), Offset(cx, cy))
                drawCircle(median, 7.dp.toPx(), Offset(cx, cy), style = Stroke(2.5.dp.toPx()))
            }
        }
        Text(FinanceFormat.money(scale.hi.centsToUnits(), cur, style), style = BrainType.meta, color = c.t3, modifier = Modifier.align(Alignment.TopStart).padding(start = 8.dp))
        Text(FinanceFormat.money(scale.lo.centsToUnits(), cur, style), style = BrainType.meta, color = c.t3, modifier = Modifier.align(Alignment.BottomStart).padding(start = 8.dp))
    }
}
