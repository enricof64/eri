// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import androidx.compose.animation.core.animateFloatAsState
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space

/**
 * Grafico a linea con area sfumata. Tocco o trascinamento: mostra il punto e
 * il valore (`label`). Pensato per serie corte (≤ 200 punti), disegnate in
 * una passata sola: niente librerie di grafici, nessun peso sull'APK.
 */
@Composable
fun LineChart(
    values: List<Double>,
    modifier: Modifier = Modifier,
    color: Color = BrainColors.Aqua,
    height: Dp = 160.dp,
    label: (Int) -> String = { "" },
    description: String = "Grafico",
) {
    if (values.size < 2) return
    var sel by remember(values) { mutableStateOf<Int?>(null) }
    // parte da 0 alla prima composizione: la linea «si disegna»
    var started by remember(values) { mutableStateOf(false) }
    LaunchedEffect(values) { started = true }
    val grow by animateFloatAsState(if (started) 1f else 0f, tween(700), label = "draw")
    val min = values.min(); val max = values.max()
    val span = (max - min).takeIf { it > 0 } ?: 1.0
    val grid = BrainTheme.colors.line
    val ink = BrainTheme.colors.bg
    Column(modifier) {
        Box(Modifier.fillMaxWidth().height(20.dp)) {
            sel?.let { i -> Text(label(i), style = MaterialTheme.typography.labelMedium, color = color) }
        }
        Canvas(
            Modifier.fillMaxWidth().height(height)
                .semantics { contentDescription = description }
                .pointerInput(values) {
                    fun pick(x: Float) { sel = ((x / size.width) * (values.size - 1)).toInt().coerceIn(0, values.size - 1) }
                    detectTapGestures(onPress = { pick(it.x) })
                }
                .pointerInput(values) {
                    // solo orizzontale: il trascinamento verticale resta allo scorrimento della pagina
                    detectHorizontalDragGestures { ch, _ ->
                        sel = ((ch.position.x / size.width) * (values.size - 1)).toInt().coerceIn(0, values.size - 1)
                    }
                },
        ) {
            val w = size.width; val h = size.height
            val pad = 6.dp.toPx()
            fun pt(i: Int) = Offset(
                w * i / (values.size - 1),
                pad + (h - 2 * pad) * (1f - ((values[i] - min) / span).toFloat()),
            )
            // griglia leggera: tre linee
            for (k in 0..2) {
                val y = pad + (h - 2 * pad) * k / 2f
                drawLine(grid, Offset(0f, y), Offset(w, y), strokeWidth = 1.dp.toPx())
            }
            val n = ((values.size - 1) * grow).toInt().coerceAtLeast(1)
            val line = Path().apply { moveTo(pt(0).x, pt(0).y); for (i in 1..n) lineTo(pt(i).x, pt(i).y) }
            val area = Path().apply { addPath(line); lineTo(pt(n).x, h); lineTo(0f, h); close() }
            drawPath(area, Brush.verticalGradient(listOf(color.copy(alpha = 0.32f), color.copy(alpha = 0f))))
            drawPath(line, color, style = Stroke(2.5.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round))
            val last = pt(n)
            drawCircle(color.copy(alpha = 0.25f), 7.dp.toPx(), last)
            drawCircle(color, 3.5.dp.toPx(), last)
            sel?.let { i ->
                val p = pt(i)
                drawLine(color.copy(alpha = 0.5f), Offset(p.x, 0f), Offset(p.x, h), strokeWidth = 1.dp.toPx())
                drawCircle(ink, 6.dp.toPx(), p)
                drawCircle(color, 4.dp.toPx(), p)
            }
        }
    }
}

/** Mini linea senza assi, per le card (andamento a colpo d'occhio). */
@Composable
fun Sparkline(values: List<Double>, modifier: Modifier = Modifier, color: Color = BrainColors.Aqua) {
    if (values.size < 2) return
    val min = values.min(); val span = (values.max() - min).takeIf { it > 0 } ?: 1.0
    Canvas(modifier) {
        val w = size.width; val h = size.height
        val p = Path()
        values.forEachIndexed { i, v ->
            val x = w * i / (values.size - 1)
            val y = h * (1f - ((v - min) / span).toFloat())
            if (i == 0) p.moveTo(x, y) else p.lineTo(x, y)
        }
        drawPath(p, color, style = Stroke(2.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round))
    }
}

/** Anello di avanzamento 0..1 con il valore al centro (punteggi di salute). */
@Composable
fun RingGauge(
    fraction: Float,
    center: String,
    caption: String,
    color: Color,
    modifier: Modifier = Modifier,
    size: Dp = 96.dp,
) {
    val f by animateFloatAsState(fraction.coerceIn(0f, 1f), tween(800), label = "ring")
    Column(modifier, horizontalAlignment = Alignment.CenterHorizontally) {
        Box(Modifier.size(size), contentAlignment = Alignment.Center) {
            Canvas(Modifier.size(size)) {
                val stroke = 9.dp.toPx()
                val inset = stroke / 2
                val arc = Size(this.size.width - stroke, this.size.height - stroke)
                drawArc(color.copy(alpha = 0.14f), 135f, 270f, false, Offset(inset, inset), arc, style = Stroke(stroke, cap = StrokeCap.Round))
                drawArc(color, 135f, 270f * f, false, Offset(inset, inset), arc, style = Stroke(stroke, cap = StrokeCap.Round))
            }
            Text(center, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold)
        }
        Text(caption, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/** Riquadro con un numero in evidenza (patrimonio, HRV, temperatura…). */
@Composable
fun StatTile(
    label: String,
    value: String,
    modifier: Modifier = Modifier,
    sub: String? = null,
    accent: Color = MaterialTheme.colorScheme.onSurface,
    icon: ImageVector? = null,
) {
    Surface(shape = MaterialTheme.shapes.medium, color = MaterialTheme.colorScheme.surfaceContainer, modifier = modifier) {
        Column(Modifier.padding(Space.md), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (icon != null) {
                    androidx.compose.material3.Icon(icon, null, tint = accent, modifier = Modifier.size(14.dp).padding(end = 0.dp))
                    androidx.compose.foundation.layout.Spacer(Modifier.size(6.dp))
                }
                Text(label.uppercase(), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            Text(value, style = MaterialTheme.typography.titleLarge, color = accent, maxLines = 1, overflow = TextOverflow.Ellipsis)
            sub?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis) }
        }
    }
}

/** Barra orizzontale proporzionale (ripartizione per gruppo). */
@Composable
fun ShareBar(parts: List<Pair<Double, Color>>, modifier: Modifier = Modifier) {
    val tot = parts.sumOf { kotlin.math.abs(it.first) }.takeIf { it > 0 } ?: return
    Canvas(modifier.fillMaxWidth().height(10.dp)) {
        var x = 0f
        val gap = 2.dp.toPx()
        parts.forEach { (v, c) ->
            val w = (size.width * (kotlin.math.abs(v) / tot)).toFloat()
            if (w > gap) drawRoundRect(c, Offset(x, 0f), Size(w - gap, size.height), androidx.compose.ui.geometry.CornerRadius(size.height / 2))
            x += w
        }
    }
}
