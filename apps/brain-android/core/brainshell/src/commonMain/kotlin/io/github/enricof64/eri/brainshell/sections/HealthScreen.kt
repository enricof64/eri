// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.FlowRowScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.staggeredgrid.LazyVerticalStaggeredGrid
import androidx.compose.foundation.lazy.staggeredgrid.StaggeredGridCells
import androidx.compose.foundation.lazy.staggeredgrid.StaggeredGridItemSpan
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Bedtime
import androidx.compose.material.icons.rounded.Bolt
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.MonitorHeart
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.HealthScore
import io.github.enricof64.eri.ui.components.LineChart
import io.github.enricof64.eri.ui.components.RingGauge
import io.github.enricof64.eri.ui.components.StatTile
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/** A category of score: its key on the server, its name, its scale and its icon. */
data class HealthKind(val key: String, val label: StringResource, val max: Double, val icon: ImageVector)

val HealthKinds = listOf(
    HealthKind("recovery", Res.string.life_health_recovery, 100.0, Icons.Rounded.Favorite),
    HealthKind("sleep", Res.string.life_health_sleep, 100.0, Icons.Rounded.Bedtime),
    HealthKind("strain", Res.string.life_health_strain, 21.0, Icons.Rounded.Bolt),
)

/** The kind's data colour in the current theme (light accents are darker). */
val HealthKind.themeColor: Color
    @Composable @androidx.compose.runtime.ReadOnlyComposable
    get() = when (key) {
        "recovery" -> BrainTheme.colors.aqua
        "sleep" -> BrainTheme.colors.lilac
        "strain" -> BrainTheme.colors.amber
        else -> BrainTheme.colors.t2
    }

/** Colour of the recovery as the person reads it: green / yellow / red. */
@Composable
@androidx.compose.runtime.ReadOnlyComposable
fun recoveryColor(v: Double?): Color = when {
    v == null -> BrainTheme.colors.t2
    v >= 67 -> BrainTheme.colors.aqua
    v >= 34 -> BrainTheme.colors.amber
    else -> BrainTheme.colors.rose
}

/** Salute (SPEC 601): the three rings, the cards of recovery, sleep and strain, then a week of bars and a trend for each. */
@Composable
fun HealthScreen(controller: HealthController) {
    LaunchedEffect(controller) { controller.start() }
    val st by controller.state.collectAsState()
    Column(Modifier.fillMaxSize()) {
        SectionHeader(stringResource(Res.string.life_health_title), stringResource(Res.string.life_health_subtitle))
        LoadBox(st, onRefresh = controller::reload) { h ->
            if (h.latest.isEmpty()) EmptyHint(Icons.Rounded.MonitorHeart, stringResource(Res.string.life_health_empty))
            else LazyVerticalStaggeredGrid(
                columns = StaggeredGridCells.Adaptive(340.dp),
                contentPadding = PaddingValues(start = Space.margin, end = Space.margin, top = 0.dp, bottom = Space.xxl * 2),
                verticalItemSpacing = Space.cardGap,
                horizontalArrangement = Arrangement.spacedBy(Space.cardGap),
                modifier = Modifier.fillMaxSize(),
            ) {
                item(span = StaggeredGridItemSpan.FullLine) { RingsCard(h) }
                h.latest["recovery"]?.let { item { RecoveryCard(it) } }
                h.latest["sleep"]?.let { item { SleepCard(it) } }
                h.latest["strain"]?.let { item { StrainCard(it) } }
                HealthKinds.forEach { k ->
                    val s = h.series[k.key].orEmpty().filter { it.value != null }
                    if (s.size >= 2) item { WeekBarsCard(k, s) }
                }
                HealthKinds.forEach { k ->
                    val s = h.series[k.key].orEmpty().filter { it.value != null }
                    if (s.size >= 3) item { TrendCard(k, s) }
                }
            }
        }
    }
}

/** The recovery / sleep / strain rings of [h], side by side. */
@Composable
fun RingsRow(h: Health, size: Dp = 96.dp) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
        HealthKinds.forEach { k ->
            val s = h.latest[k.key] ?: return@forEach
            val color = if (k.key == "recovery") recoveryColor(s.value) else k.themeColor
            RingGauge(((s.value ?: 0.0) / k.max).toFloat(), fmt1(s.value) + if (k.max == 100.0) "%" else "", stringResource(k.label), color, size = size)
        }
    }
}

@Composable
private fun RingsCard(h: Health) {
    val at = h.latest.values.mapNotNull { it.at }.maxOrNull()
    SectionCard(stringResource(Res.string.life_health_today), Icons.Rounded.MonitorHeart, recoveryColor(h.latest["recovery"]?.value),
        trailing = { at?.let { Text(stringResource(Res.string.life_health_updated, relativeDayText(it), timeText(it)), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) } }) {
        RingsRow(h)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Tiles(content: @Composable FlowRowScope.() -> Unit) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalArrangement = Arrangement.spacedBy(Space.sm), maxItemsInEachRow = 2) { content() }
}

@Composable
private fun RecoveryCard(s: HealthScore) {
    SectionCard(stringResource(Res.string.life_health_recovery), Icons.Rounded.Favorite, recoveryColor(s.value)) {
        Tiles {
            val m = Modifier.weight(1f).widthIn(min = 120.dp)
            StatTile("HRV", fmt1(s.component("hrv_rmssd_milli")) + " ms", m, accent = BrainTheme.colors.aqua)
            StatTile(stringResource(Res.string.life_health_resting_hr), fmt1(s.component("resting_heart_rate")) + " bpm", m)
            StatTile("SpO₂", fmt1(s.component("spo2_percentage")) + "%", m)
            StatTile(stringResource(Res.string.life_health_skin_temp), fmt1(s.component("skin_temp_celsius")) + " °C", m)
        }
        s.provider?.let { Spacer(Modifier.height(Space.sm)); Text(stringResource(Res.string.life_health_source, it), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
    }
}

@Composable
private fun SleepCard(s: HealthScore) {
    SectionCard(stringResource(Res.string.life_health_sleep), Icons.Rounded.Bedtime, BrainTheme.colors.lilac) {
        val parts = listOf(
            "duration" to stringResource(Res.string.life_health_duration), "stages" to stringResource(Res.string.life_health_stages),
            "interruptions" to stringResource(Res.string.life_health_continuity), "consistency" to stringResource(Res.string.life_health_regularity),
        )
        parts.forEach { (k, label) ->
            val v = s.component(k) ?: return@forEach
            Row(Modifier.fillMaxWidth().height(28.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(label, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(0.38f))
                LinearProgressIndicator(
                    progress = { (v / 100.0).toFloat().coerceIn(0f, 1f) },
                    color = BrainTheme.colors.lilac, trackColor = BrainTheme.colors.lilac.copy(alpha = 0.14f),
                    modifier = Modifier.weight(0.5f),
                )
                Text(fmt1(v), style = MaterialTheme.typography.labelMedium, modifier = Modifier.weight(0.12f), textAlign = TextAlign.End)
            }
        }
    }
}

@Composable
private fun StrainCard(s: HealthScore) {
    SectionCard(stringResource(Res.string.life_health_strain), Icons.Rounded.Bolt, BrainTheme.colors.amber) {
        Tiles {
            val m = Modifier.weight(1f).widthIn(min = 120.dp)
            StatTile(stringResource(Res.string.life_health_score), fmt1(s.value) + " / 21", m, accent = BrainTheme.colors.amber)
            StatTile(stringResource(Res.string.life_health_energy), s.component("kilojoule")?.let { "${(it / 4.184).toInt()} kcal" } ?: "—", m)
            StatTile(stringResource(Res.string.life_health_avg_hr), fmt1(s.component("average_heart_rate")) + " bpm", m)
            StatTile(stringResource(Res.string.life_health_max_hr), fmt1(s.component("max_heart_rate")) + " bpm", m)
        }
    }
}

/** The last 7 days as bars (radius 6): the latest in the metric colour, the others s3. */
@Composable
private fun WeekBarsCard(k: HealthKind, series: List<HealthScore>) {
    val c = BrainTheme.colors
    val days = series.sortedBy { it.at }.associateBy { (it.at ?: "").take(10) }.values.toList().takeLast(7)
    val max = (days.maxOfOrNull { it.value ?: 0.0 } ?: 0.0).coerceAtLeast(k.max * 0.25)
    SectionCard(stringResource(Res.string.life_health_week, stringResource(k.label)), k.icon, k.themeColor) {
        Row(Modifier.fillMaxWidth().height(96.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.Bottom) {
            days.forEachIndexed { i, d ->
                val last = i == days.lastIndex
                Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    if (last) Text(fmt1(d.value), style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t1)
                    Box(
                        Modifier.fillMaxWidth().height((64 * ((d.value ?: 0.0) / max).toFloat().coerceIn(0.04f, 1f)).dp)
                            .clip(RoundedCornerShape(Radii.tag)).background(if (last) k.themeColor else c.s3),
                    )
                    Text(narrowWeekday(d.at ?: ""), style = BrainType.overline.copy(fontSize = BrainFontSize.s11), color = c.t3)
                }
            }
        }
    }
}

@Composable
private fun TrendCard(k: HealthKind, series: List<HealthScore>) {
    // oldest to newest; one value a day (the day's last)
    val pts = series.sortedBy { it.at }.associateBy { (it.at ?: "").take(10) }.values.toList()
    val months = stringArrayResource(Res.array.sec_months_short)
    val labels = pts.map { "${dateShort(it.at, months)} · ${fmt1(it.value)}" }
    val name = stringResource(k.label)
    SectionCard(stringResource(Res.string.life_health_trend, name), k.icon, k.themeColor) {
        LineChart(
            pts.map { it.value ?: 0.0 }, color = k.themeColor, height = 110.dp,
            label = { i -> labels[i] },
            description = pluralStringResource(Res.plurals.life_health_chart, pts.size, name, pts.size),
        )
        Text(
            pluralStringResource(Res.plurals.life_health_days_average, pts.size, pts.size, fmt1(pts.mapNotNull { it.value }.average())),
            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}
