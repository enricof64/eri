// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.semantics.ProgressBarRangeInfo
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.semantics.semantics
import org.jetbrains.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlin.math.roundToInt

/**
 * How full an agent's context window is, like Claude Code's ring: a small
 * circle that fills green → amber → red. Shared by ERI Code (Pi's context) and
 * ERI Chat (conversation condensation): the caller passes the numbers, the
 * engine's threshold and the texts (this module has no string resources).
 *
 * The rules are the web dashboard's (`eri-brain-dashboard/js/chat/context-ring.js`):
 * green below 50 %, amber from 50 %, red from where the engine condenses or
 * compacts by itself ([ContextRingMath.highFrom]), 80 % when it is not known.
 */
enum class ContextLevel { LOW, MID, HIGH }

/** Pure helpers of the ring: unit-tested without Android. */
object ContextRingMath {
    const val MID_FROM = 50.0

    /** Red from here when the engine's threshold is not known. */
    const val HIGH_FROM = 80.0

    /** Where red starts: the engine's threshold in percent (0 < t ≤ 100), or [HIGH_FROM]. */
    fun highFrom(thresholdPercent: Double?): Double =
        thresholdPercent?.takeIf { it > 0.0 && it <= 100.0 && !it.isNaN() } ?: HIGH_FROM

    /** A threshold in tokens (ERI Code's `threshold`) as a percent of [window]; null = unknown. */
    fun thresholdPercent(thresholdTokens: Long?, window: Long): Double? =
        if (thresholdTokens != null && thresholdTokens > 0 && window > 0) thresholdTokens * 100.0 / window else null

    /** The colour band of [percent] with red from [highFrom] (percent; sanitised by [highFrom]). */
    fun level(percent: Double?, highFrom: Double = HIGH_FROM): ContextLevel {
        val p = percent ?: return ContextLevel.LOW
        val high = highFrom(highFrom)
        return when {
            p >= high -> ContextLevel.HIGH
            p >= MID_FROM -> ContextLevel.MID
            else -> ContextLevel.LOW
        }
    }

    /** The arc to draw, 0..1. */
    fun fraction(percent: Double?): Float = ((percent ?: 0.0) / 100.0).coerceIn(0.0, 1.0).toFloat()

    /** 84000 → "84k", 1500 → "1.5k", 1_200_000 → "1.2M", 950 → "950". */
    fun tokens(n: Long): String = when {
        n < 1_000 -> n.toString()
        n < 10_000 -> oneDecimal(n / 1_000.0) + "k"
        n < 1_000_000 -> "${(n / 1_000.0).roundToInt()}k"
        else -> oneDecimal(n / 1_000_000.0) + "M"
    }

    /** 42.4 → "42", 0.3 → "<1" (something is used), null → "?". */
    fun percent(p: Double?): String = when {
        p == null -> "?"
        p > 0 && p < 1 -> "<1"
        else -> p.roundToInt().coerceIn(0, 100).toString()
    }

    private fun oneDecimal(v: Double): String {
        val r = (v * 10).roundToInt() / 10.0
        return if (r == r.toLong().toDouble()) r.toLong().toString() else r.toString()
    }
}

/** The three colours of the ring. */
@Immutable
data class ContextRingPalette(val low: Color, val mid: Color, val high: Color) {
    fun of(level: ContextLevel): Color = when (level) {
        ContextLevel.LOW -> low
        ContextLevel.MID -> mid
        ContextLevel.HIGH -> high
    }
}

/**
 * The ring's colours: the SAME values as the web dashboard's `--green`,
 * `--amber` and `--red` tokens (`eri-brain-dashboard/css/tokens.css`), dark and
 * light, so a 60 % chat looks the same on the phone and in the browser.
 */
object ContextRingColors {
    val Dark = ContextRingPalette(low = Color(0xFF5DDC9A), mid = Color(0xFFF5B76C), high = Color(0xFFFF6B6B))
    val Light = ContextRingPalette(low = Color(0xFF12925C), mid = Color(0xFFA96C0F), high = Color(0xFFD63B3B))

    val Green: Color get() = Dark.low

    /** Dark palette (the apps' theme is dark). */
    fun of(level: ContextLevel): Color = Dark.of(level)

    /** The palette that fits the current theme. */
    @Composable
    fun current(): ContextRingPalette =
        if (MaterialTheme.colorScheme.surface.luminance() > 0.5f) Light else Dark
}

/**
 * The ring alone: [percent] null = unknown (empty ring). [highFrom] = where red
 * starts (the engine's threshold, percent). The arc and colour glide like the
 * web ring (0.4 s); with system animations off they jump.
 */
@Composable
fun ContextRing(
    percent: Double?,
    description: String,
    modifier: Modifier = Modifier,
    size: Dp = 20.dp,
    stroke: Dp = 3.dp,
    highFrom: Double = ContextRingMath.HIGH_FROM,
) {
    val target = ContextRingColors.current().of(ContextRingMath.level(percent, highFrom))
    val color by animateColorAsState(target, tween(400), label = "ring-colour")
    val track = MaterialTheme.colorScheme.outlineVariant
    val sweep by animateFloatAsState(360f * ContextRingMath.fraction(percent), tween(400), label = "ring-sweep")
    Canvas(modifier.size(size).semantics { contentDescription = description }) {
        val w = stroke.toPx()
        val d = this.size.minDimension - w
        val topLeft = Offset(w / 2, w / 2)
        drawArc(track, 0f, 360f, false, topLeft, Size(d, d), style = Stroke(w))
        if (sweep > 0.5f) drawArc(color, -90f, sweep, false, topLeft, Size(d, d), style = Stroke(w, cap = StrokeCap.Round))
    }
}

/**
 * Texts of [ContextRingButton]'s popover, laid out like the web popover:
 * [title] «Contesto della conversazione», a meter, [usage] «Usati 84k di 200k
 * token · 42 %», [note] «Condensazione automatica al 75 %», [extra] e.g.
 * «Condensata 2 volte», [action] «Condensa ora» (null = no button),
 * [description] for screen readers.
 */
data class ContextRingLabels(
    val usage: String,
    val note: String,
    val extra: String? = null,
    val action: String? = null,
    val description: String,
    val title: String? = null,
)

/** The popover's bar: same colour as the ring, a progress bar for screen readers. */
@Composable
fun ContextMeter(percent: Double?, color: Color, label: String, modifier: Modifier = Modifier) {
    val f = ContextRingMath.fraction(percent)
    Box(
        modifier.fillMaxWidth().height(6.dp).clip(CircleShape)
            .background(MaterialTheme.colorScheme.surfaceContainerHighest)
            .semantics {
                contentDescription = label
                progressBarRangeInfo = ProgressBarRangeInfo(f, 0f..1f)
            },
    ) {
        if (f > 0f) Box(Modifier.fillMaxHeight().fillMaxWidth(f).clip(CircleShape).background(color))
    }
}

/**
 * The ring as a button: a tap opens a popover with the numbers and the action.
 * [highFrom] = where red starts (percent); [actionBusy] = the action is running
 * (spinner, button disabled).
 */
@Composable
fun ContextRingButton(
    percent: Double?,
    labels: ContextRingLabels,
    modifier: Modifier = Modifier,
    actionEnabled: Boolean = true,
    onAction: () -> Unit = {},
    highFrom: Double = ContextRingMath.HIGH_FROM,
    actionBusy: Boolean = false,
    closeOnAction: Boolean = true,
) {
    var open by remember { mutableStateOf(false) }
    val color = ContextRingColors.current().of(ContextRingMath.level(percent, highFrom))
    Box(modifier) {
        IconButton(onClick = { open = true }) {
            ContextRing(percent, labels.description, highFrom = highFrom)
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            Column(
                Modifier.widthIn(min = 220.dp, max = 300.dp).padding(horizontal = 16.dp, vertical = 8.dp),
                horizontalAlignment = Alignment.Start,
            ) {
                labels.title?.let {
                    Text(it, style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.onSurface)
                    ContextMeter(percent, color, it, Modifier.padding(top = 6.dp, bottom = 6.dp))
                }
                Text(labels.usage, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurface)
                Text(labels.note, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(top = 4.dp))
                labels.extra?.let {
                    Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(top = 2.dp))
                }
                labels.action?.let { a ->
                    FilledTonalButton(
                        onClick = { if (closeOnAction) open = false; onAction() },
                        enabled = actionEnabled && !actionBusy,
                        modifier = Modifier.padding(top = 8.dp),
                    ) {
                        if (actionBusy) {
                            CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                            Spacer(Modifier.width(8.dp))
                        }
                        Text(a)
                    }
                }
            }
        }
    }
}

@Preview(name = "Context ring bands", backgroundColor = 0xFF0D0F12, showBackground = true)
@Composable
private fun ContextRingPreview() {
    BrainTheme {
        Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
            listOf(null, 20.0, 55.0, 74.0, 76.0, 92.0).forEach { p ->
                ContextRing(p, "ring", Modifier.padding(4.dp), size = 28.dp, highFrom = 75.0)
            }
        }
    }
}
