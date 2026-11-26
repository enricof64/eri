package io.github.enricof64.eri.ui.sections

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.staggeredgrid.LazyVerticalStaggeredGrid
import androidx.compose.foundation.lazy.staggeredgrid.StaggeredGridCells
import androidx.compose.foundation.lazy.staggeredgrid.StaggeredGridItemSpan
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.TrendingDown
import androidx.compose.material.icons.automirrored.rounded.TrendingUp
import androidx.compose.material.icons.rounded.AccountBalance
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.PieChart
import androidx.compose.material.icons.rounded.ShowChart
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.FinanceAccount
import io.github.enricof64.eri.ui.components.LineChart
import io.github.enricof64.eri.ui.components.ShareBar
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.today.ItFormat
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.text.NumberFormat
import java.util.Locale
import io.github.enricof64.eri.brainshell.sections.SectionCard
import io.github.enricof64.eri.brainshell.sections.Pill
import io.github.enricof64.eri.brainshell.sections.SectionHeader

/** Amounts in the device locale («12,345 €»), with cents only where they matter. */
object Money {
    private val it: Locale get() = Locale.getDefault()
    fun eur(v: Double, cents: Boolean = false, currency: String = "EUR"): String {
        val nf = NumberFormat.getNumberInstance(it).apply {
            maximumFractionDigits = if (cents) 2 else 0
            minimumFractionDigits = if (cents) 2 else 0
        }
        val sym = if (currency == "EUR") "€" else currency
        return "${nf.format(v)} $sym"
    }
    fun signed(v: Double): String = (if (v > 0) "+" else if (v < 0) "−" else "") + eur(kotlin.math.abs(v))
    fun pct(p: Double): String = (if (p > 0) "+" else if (p < 0) "−" else "") +
        String.format(it, "%.1f%%", kotlin.math.abs(p))
}

/** Periodi del grafico: giorni chiesti al server. */
enum class FinancePeriod(val label: String, val days: Int) { M1("1M", 31), M3("3M", 92), M6("6M", 183), Y1("1A", 366), Y2("2A", 731) }

data class FinanceUi(val period: FinancePeriod = FinancePeriod.M6, val data: Load<Finance> = Load.Loading)

class FinanceViewModel(app: AppContainer) : SectionViewModel(app) {
    private val _state = MutableStateFlow(FinanceUi())
    val state: StateFlow<FinanceUi> = _state.asStateFlow()
    /** Cache per periodo: cambiare scheda avanti e indietro non ricarica. */
    private val cache = HashMap<FinancePeriod, Finance>()
    private var job: Job? = null

    /** Debug design gallery: fixed sample data, no server. */
    internal fun preview(f: Finance) { job?.cancel(); _state.update { it.copy(data = Load.Ok(f)) } }

    init { reload() }
    override fun onProfileChanged() { cache.clear(); _state.value = FinanceUi(); reload() }

    fun setPeriod(p: FinancePeriod) {
        _state.update { it.copy(period = p) }
        cache[p]?.let { c -> _state.update { it.copy(data = Load.Ok(c)) }; return }
        reload()
    }

    fun reload() {
        job?.cancel()
        val p = _state.value.period
        _state.update { s -> s.copy(data = (s.data as? Load.Ok)?.copy(refreshing = true) ?: Load.Loading) }
        job = viewModelScope.launch {
            val r = try {
                Load.Ok(repo.api().finance(p.days).also { cache[p] = it })
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Finanza non disponibile")
            }
            _state.update { it.copy(data = r) }
        }
    }
}

/** Colore stabile per gruppo di conti. */
@androidx.compose.runtime.Composable @androidx.compose.runtime.ReadOnlyComposable
fun groupColor(name: String?): Color = when ((name ?: "").lowercase()) {
    "liquidità", "liquidita", "cash" -> BrainTheme.colors.aqua
    "investimenti", "investments" -> BrainTheme.colors.lilac
    "immobili", "real estate" -> BrainTheme.colors.amber
    "debiti", "prestiti", "loans" -> BrainTheme.colors.rose
    else -> BrainTheme.colors.t2
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun FinanceScreen() {
    val app = LocalContext.current.container
    val vm = viewModel { FinanceViewModel(app) }
    val ui by vm.state.collectAsStateWithLifecycle()
    Column(Modifier.fillMaxSize()) {
        SectionHeader("Finanza", "Wealthfolio · sola lettura")
        LoadBox(ui.data, onRetry = vm::reload) { f, refreshing ->
            PullToRefreshBox(isRefreshing = refreshing, onRefresh = vm::reload, modifier = Modifier.fillMaxSize()) {
                LazyVerticalStaggeredGrid(
                    columns = StaggeredGridCells.Adaptive(360.dp),
                    contentPadding = PaddingValues(start = Space.margin, end = Space.margin, top = 0.dp, bottom = Space.xxl * 2),
                    verticalItemSpacing = Space.cardGap,
                    horizontalArrangement = Arrangement.spacedBy(Space.cardGap),
                    modifier = Modifier.fillMaxSize(),
                ) {
                    item(span = StaggeredGridItemSpan.FullLine) { NetWorthHero(f, ui.period, vm::setPeriod) }
                    item { GroupsCard(f) }
                    item { AccountsCard(f) }
                }
            }
        }
    }
}

@Composable
private fun NetWorthHero(f: Finance, period: FinancePeriod, onPeriod: (FinancePeriod) -> Unit) {
    SectionCard("Patrimonio netto", Icons.Rounded.ShowChart, BrainTheme.colors.aqua) {
        Text(Money.eur(f.total), style = io.github.enricof64.eri.ui.theme.BrainType.bigNumber.copy(fontSize = 36.sp, lineHeight = 38.sp, letterSpacing = (-1.3).sp), color = BrainTheme.colors.t1)
        Spacer(Modifier.height(Space.xs))
        androidx.compose.foundation.layout.FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            f.change30d?.let { c -> ChangePill(c.delta, c.pct, "30 giorni") }
            f.changePeriod?.takeIf { period.days > 31 }?.let { c -> ChangePill(c.delta, c.pct, period.label) }
        }
        Spacer(Modifier.height(Space.md))
        if (f.history.size >= 2) {
            LineChart(
                f.history.map { it.value },
                // the line is data: rose when the period went down, aqua when up
                color = if (f.history.last().value < f.history.first().value) BrainTheme.colors.rose else BrainTheme.colors.aqua,
                height = 170.dp,
                label = { i -> f.history[i].let { "${ItFormat.dateShort(it.date)} · ${Money.eur(it.value)}" } },
                description = "Andamento del patrimonio: da ${Money.eur(f.history.first().value)} a ${Money.eur(f.history.last().value)}",
            )
            Row(Modifier.fillMaxWidth().padding(top = Space.xs)) {
                Text(ItFormat.dateShort(f.history.first().date), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
                Text(ItFormat.dateShort(f.history.last().date), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        } else {
            Text(f.historyError?.let { "Andamento non disponibile — $it" } ?: "Andamento non ancora disponibile",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Spacer(Modifier.height(Space.md))
        ChipRow(FinancePeriod.entries, period, { it.label }, { it?.let(onPeriod) }, allLabel = null, gutter = 0.dp)
        if (f.mixedDates) {
            Spacer(Modifier.height(Space.sm))
            Row(verticalAlignment = Alignment.Top) {
                Icon(Icons.Rounded.Info, null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(14.dp).padding(top = 2.dp))
                Spacer(Modifier.width(Space.sm))
                Text(
                    "Valutazioni non tutte dello stesso giorno: dal ${ItFormat.dateShort(f.asOfOldest)} al ${ItFormat.dateShort(f.asOf)}.",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
fun ChangePill(delta: Double, pct: Double?, period: String) {
    val up = delta >= 0
    Pill(
        Money.signed(delta) + (pct?.let { " (${Money.pct(it)})" } ?: "") + " · $period",
        color = if (up) BrainTheme.colors.aqua else BrainTheme.colors.rose,
        icon = if (up) Icons.AutoMirrored.Rounded.TrendingUp else Icons.AutoMirrored.Rounded.TrendingDown,
    )
}

@Composable
private fun GroupsCard(f: Finance) {
    SectionCard("Ripartizione", Icons.Rounded.PieChart, BrainTheme.colors.lilac) {
        if (f.groups.isEmpty()) { Text("—", color = MaterialTheme.colorScheme.onSurfaceVariant); return@SectionCard }
        ShareBar(f.groups.filter { it.value > 0 }.map { it.value to groupColor(it.name) })
        Spacer(Modifier.height(Space.md))
        val pos = f.groups.filter { it.value > 0 }.sumOf { it.value }.takeIf { it > 0 } ?: 1.0
        f.groups.forEach { g ->
            Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(10.dp).clip(CircleShape).background(groupColor(g.name)))
                Spacer(Modifier.width(Space.sm))
                Text(g.name ?: "—", style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                if (g.value > 0) Text(Money.pct(g.value / pos * 100).removePrefix("+"), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.width(Space.md))
                Text(Money.eur(g.value), style = MaterialTheme.typography.titleSmall)
            }
        }
    }
}

@Composable
private fun AccountsCard(f: Finance) {
    var showAll by rememberSaveable { mutableStateOf(false) }
    val zero = f.accounts.size - f.activeAccounts.size
    SectionCard(
        "Conti", Icons.Rounded.AccountBalance, BrainTheme.colors.amber,
        trailing = { Pill("${f.activeAccounts.size}", color = BrainTheme.colors.amber) },
    ) {
        val list = if (showAll) f.accounts else f.activeAccounts
        list.forEachIndexed { i, a ->
            if (i > 0) HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            AccountRow(a, stale = a.asOf != null && f.asOf != null && a.asOf != f.asOf)
        }
        if (zero > 0) {
            Spacer(Modifier.height(Space.sm))
            androidx.compose.material3.TextButton(onClick = { showAll = !showAll }) {
                Text(if (showAll) "Nascondi i conti a zero" else "Mostra anche $zero conti a zero")
            }
        }
    }
}

@Composable
private fun AccountRow(a: FinanceAccount, stale: Boolean) {
    Row(Modifier.fillMaxWidth().padding(vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(8.dp).clip(CircleShape).background(groupColor(a.group)))
        Spacer(Modifier.width(Space.md))
        Column(Modifier.weight(1f)) {
            Text(a.name, style = MaterialTheme.typography.bodyLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(
                listOfNotNull(a.group?.takeIf { it.isNotBlank() }, a.asOf?.let { "al " + ItFormat.relativeDay(it) }).joinToString(" · "),
                style = MaterialTheme.typography.bodySmall,
                color = if (stale) BrainTheme.colors.amber else MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Text(
            Money.eur(a.value, cents = kotlin.math.abs(a.value) < 1000, currency = "EUR"),
            style = MaterialTheme.typography.titleSmall,
            color = if (a.value < 0) BrainTheme.colors.rose else MaterialTheme.colorScheme.onSurface,
        )
    }
}
