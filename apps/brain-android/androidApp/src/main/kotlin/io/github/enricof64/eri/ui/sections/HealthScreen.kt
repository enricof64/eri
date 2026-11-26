package io.github.enricof64.eri.ui.sections

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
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
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Bedtime
import androidx.compose.material.icons.rounded.Bolt
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.MonitorHeart
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.layout.Box
import androidx.compose.ui.draw.clip
import androidx.compose.foundation.background
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.HealthScore
import io.github.enricof64.eri.ui.components.LineChart
import io.github.enricof64.eri.ui.components.RingGauge
import io.github.enricof64.eri.ui.components.StatTile
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.today.ItFormat
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import io.github.enricof64.eri.brainshell.sections.SectionCard
import io.github.enricof64.eri.brainshell.sections.SectionHeader

class HealthViewModel(app: AppContainer) : SectionViewModel(app) {
    private val _state = MutableStateFlow<Load<Health>>(Load.Loading)
    val state: StateFlow<Load<Health>> = _state.asStateFlow()

    /** Debug design gallery: fixed sample data, no server. */
    internal fun preview(h: Health) { _state.value = Load.Ok(h) }

    init { reload() }
    override fun onProfileChanged() { _state.value = Load.Loading; reload() }

    fun reload() {
        (_state.value as? Load.Ok)?.let { _state.value = it.copy(refreshing = true) }
        viewModelScope.launch {
            val r = try {
                Load.Ok(repo.api().health(limit = 60))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Salute non disponibile")
            }
            _state.update { r }
        }
    }
}

/** Una categoria di punteggio: come si chiama, su che scala, che colore. */
data class HealthKind(val key: String, val label: String, val max: Double, val icon: ImageVector)

val HealthKinds = listOf(
    HealthKind("recovery", "Recupero", 100.0, Icons.Rounded.Favorite),
    HealthKind("sleep", "Sonno", 100.0, Icons.Rounded.Bedtime),
    HealthKind("strain", "Sforzo", 21.0, Icons.Rounded.Bolt),
)

/** The kind's data colour in the current theme (light accents are darker). */
val HealthKind.themeColor: Color
    @androidx.compose.runtime.Composable @androidx.compose.runtime.ReadOnlyComposable
    get() = when (key) {
        "recovery" -> BrainTheme.colors.aqua
        "sleep" -> BrainTheme.colors.lilac
        "strain" -> BrainTheme.colors.amber
        else -> BrainTheme.colors.t2
    }

/** Colore del recupero come lo legge chi lo usa: verde / giallo / rosso. */
@androidx.compose.runtime.Composable @androidx.compose.runtime.ReadOnlyComposable
fun recoveryColor(v: Double?): Color = when {
    v == null -> BrainTheme.colors.t2
    v >= 67 -> BrainTheme.colors.aqua
    v >= 34 -> BrainTheme.colors.amber
    else -> BrainTheme.colors.rose
}

fun fmt1(v: Double?): String = v?.let { if (it % 1.0 == 0.0) it.toInt().toString() else String.format(java.util.Locale.getDefault(), "%.1f", it) } ?: "—"

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HealthScreen() {
    val app = LocalContext.current.container
    val vm = viewModel { HealthViewModel(app) }
    val st by vm.state.collectAsStateWithLifecycle()
    Column(Modifier.fillMaxSize()) {
        SectionHeader("Salute", "Open Wearables · recupero, sonno, sforzo")
        LoadBox(st, onRetry = vm::reload) { h, refreshing ->
            PullToRefreshBox(isRefreshing = refreshing, onRefresh = vm::reload, modifier = Modifier.fillMaxSize()) {
                if (h.latest.isEmpty()) EmptyHint(Icons.Rounded.MonitorHeart, "Nessun dato dai dispositivi indossabili")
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
}

@Composable
fun RingsRow(h: Health, size: androidx.compose.ui.unit.Dp = 96.dp) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
        HealthKinds.forEach { k ->
            val s = h.latest[k.key] ?: return@forEach
            val color = if (k.key == "recovery") recoveryColor(s.value) else k.themeColor
            RingGauge(((s.value ?: 0.0) / k.max).toFloat(), fmt1(s.value) + if (k.max == 100.0) "%" else "", k.label, color, size = size)
        }
    }
}

@Composable
private fun RingsCard(h: Health) {
    val at = h.latest.values.mapNotNull { it.at }.maxOrNull()
    SectionCard("Oggi", Icons.Rounded.MonitorHeart, recoveryColor(h.latest["recovery"]?.value),
        trailing = { at?.let { Text("agg. " + ItFormat.relativeDay(it) + " " + ItFormat.time(it), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) } }) {
        RingsRow(h)
    }
}

@Composable
private fun Tiles(content: @Composable androidx.compose.foundation.layout.FlowRowScope.() -> Unit) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalArrangement = Arrangement.spacedBy(Space.sm), maxItemsInEachRow = 2) { content() }
}

@Composable
private fun RecoveryCard(s: HealthScore) {
    SectionCard("Recupero", Icons.Rounded.Favorite, recoveryColor(s.value)) {
        Tiles {
            val m = Modifier.weight(1f).widthIn(min = 120.dp)
            StatTile("HRV", fmt1(s.component("hrv_rmssd_milli")) + " ms", m, accent = BrainTheme.colors.aqua)
            StatTile("FC a riposo", fmt1(s.component("resting_heart_rate")) + " bpm", m)
            StatTile("SpO₂", fmt1(s.component("spo2_percentage")) + "%", m)
            StatTile("Temp. pelle", fmt1(s.component("skin_temp_celsius")) + " °C", m)
        }
        s.provider?.let { Spacer(Modifier.height(Space.sm)); Text("fonte: $it", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
    }
}

@Composable
private fun SleepCard(s: HealthScore) {
    SectionCard("Sonno", Icons.Rounded.Bedtime, BrainTheme.colors.lilac) {
        val parts = listOf("duration" to "Durata", "stages" to "Fasi", "interruptions" to "Continuità", "consistency" to "Regolarità")
        parts.forEach { (k, label) ->
            val v = s.component(k) ?: return@forEach
            Row(Modifier.fillMaxWidth().height(28.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(label, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(0.38f))
                androidx.compose.material3.LinearProgressIndicator(
                    progress = { (v / 100.0).toFloat().coerceIn(0f, 1f) },
                    color = BrainTheme.colors.lilac, trackColor = BrainTheme.colors.lilac.copy(alpha = 0.14f),
                    modifier = Modifier.weight(0.5f),
                )
                Text(fmt1(v), style = MaterialTheme.typography.labelMedium, modifier = Modifier.weight(0.12f), textAlign = androidx.compose.ui.text.style.TextAlign.End)
            }
        }
    }
}

@Composable
private fun StrainCard(s: HealthScore) {
    SectionCard("Sforzo", Icons.Rounded.Bolt, BrainTheme.colors.amber) {
        Tiles {
            val m = Modifier.weight(1f).widthIn(min = 120.dp)
            StatTile("Punteggio", fmt1(s.value) + " / 21", m, accent = BrainTheme.colors.amber)
            StatTile("Energia", s.component("kilojoule")?.let { "${(it / 4.184).toInt()} kcal" } ?: "—", m)
            StatTile("FC media", fmt1(s.component("average_heart_rate")) + " bpm", m)
            StatTile("FC max", fmt1(s.component("max_heart_rate")) + " bpm", m)
        }
    }
}

/** The last 7 days as bars (radius 6): the latest in the metric colour, the others s3. */
@Composable
private fun WeekBarsCard(k: HealthKind, series: List<HealthScore>) {
    val c = BrainTheme.colors
    val days = series.sortedBy { it.at }.associateBy { (it.at ?: "").take(10) }.values.toList().takeLast(7)
    val max = (days.maxOfOrNull { it.value ?: 0.0 } ?: 0.0).coerceAtLeast(k.max * 0.25)
    SectionCard("${k.label} · settimana", k.icon, k.themeColor) {
        Row(Modifier.fillMaxWidth().height(96.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.Bottom) {
            days.forEachIndexed { i, d ->
                val last = i == days.lastIndex
                androidx.compose.foundation.layout.Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    if (last) Text(fmt1(d.value), style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = 10.sp), color = c.t1)
                    Box(
                        Modifier.fillMaxWidth().height((64 * ((d.value ?: 0.0) / max).toFloat().coerceIn(0.04f, 1f)).dp)
                            .clip(androidx.compose.foundation.shape.RoundedCornerShape(6.dp)).background(if (last) k.themeColor else c.s3),
                    )
                    Text(
                        runCatching { java.time.LocalDate.parse((d.at ?: "").take(10)).dayOfWeek.getDisplayName(java.time.format.TextStyle.NARROW, androidx.compose.ui.text.intl.Locale.current.platformLocale) }.getOrDefault("·"),
                        style = io.github.enricof64.eri.ui.theme.BrainType.overline.copy(fontSize = 10.sp), color = c.t3,
                    )
                }
            }
        }
    }
}

@Composable
private fun TrendCard(k: HealthKind, series: List<HealthScore>) {
    // dal più vecchio al più recente; un valore per giorno (l'ultimo del giorno)
    val pts = series.sortedBy { it.at }.associateBy { (it.at ?: "").take(10) }.values.toList()
    SectionCard("${k.label} · andamento", k.icon, k.themeColor) {
        LineChart(
            pts.map { it.value ?: 0.0 }, color = k.themeColor, height = 110.dp,
            label = { i -> "${ItFormat.dateShort(pts[i].at)} · ${fmt1(pts[i].value)}" },
            description = "${k.label}: ${pts.size} giorni",
        )
        Text("${pts.size} giorni con dati · media ${fmt1(pts.mapNotNull { it.value }.average())}",
            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}
