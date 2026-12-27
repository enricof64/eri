// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.finance

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.brainshell.sections.ChipRow
import io.github.enricof64.eri.brainshell.sections.SectionHeader
import io.github.enricof64.eri.finance.BudgetController
import io.github.enricof64.eri.finance.FinanceApi
import io.github.enricof64.eri.finance.isOn
import io.github.enricof64.eri.finance.FinanceDemoSource
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.FinanceReason
import io.github.enricof64.eri.finance.FinanceRepository
import io.github.enricof64.eri.finance.FinanceStatus
import io.github.enricof64.eri.finance.HouseholdController
import io.github.enricof64.eri.finance.householdVisible
import io.github.enricof64.eri.finance.MemoryFinanceCache
import io.github.enricof64.eri.finance.PortfolioController
import io.github.enricof64.eri.finance.TodayController
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CoroutineScope
import org.jetbrains.compose.resources.stringResource

/** The state holders of the finance screens for one profile, built once and shared by the tabs (SPEC §906). */
internal class FinanceModule(val repo: FinanceRepository, scope: CoroutineScope, val demo: Boolean = false) {
    val today = TodayController(repo, scope)
    val portfolio = PortfolioController(repo, scope)
    val budget = BudgetController(repo, scope)
    val household = HouseholdController(repo, scope)

    fun stop() { today.stop(); portfolio.stop(); budget.stop(); household.stop() }
}

private fun nowMs(): Long = kotlin.time.Clock.System.now().toEpochMilliseconds()

/**
 * The module of the active profile, or null while it is being made (or when there is no profile). One repository per profile with its
 * own memory cache, so a payload never crosses to another profile; a profile switch makes a new one.
 */
@Composable
internal fun rememberFinanceModule(repository: BrainRepository, profileKey: String?, demo: Boolean = false): FinanceModule? {
    val scope = rememberCoroutineScope()
    val module by produceState<FinanceModule?>(null, repository, profileKey, demo) {
        value = if (demo) {
            FinanceModule(FinanceDemoSource.repository(::nowMs), scope, demo = true)
        } else runCatching {
            val call = repository.activeCall()
            FinanceModule(
                FinanceRepository(FinanceApi(call.serverUrl, call.token, call.http), owner = call.profileId, cache = MemoryFinanceCache(), nowMs = ::nowMs),
                scope,
            )
        }.getOrNull()
    }
    DisposableEffect(module) { onDispose { module?.stop() } }
    return module
}

/**
 * The Finance section of ERI Brain (SPEC §906). With the server's Finance view off it draws the [classic] overview under a one-line
 * note, so nobody loses the page they had; with it on, the new Today screen, and (in the next steps) Portfolio and Budget.
 * [onAsk] starts a conversation with the advisor with the question the person picked.
 */
@Composable
fun FinanceEntry(
    repository: BrainRepository,
    profileKey: String?,
    onAsk: (String) -> Unit,
    classic: @Composable () -> Unit,
    demo: Boolean = false,
) {
    val module = rememberFinanceModule(repository, profileKey, demo)
    if (module == null) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            CircularProgressIndicator(color = BrainTheme.colors.t2, strokeWidth = 2.dp, modifier = Modifier.padding(Space.xl))
        }
        return
    }
    FinanceHome(module, onAsk, classic)
}

@Composable
internal fun FinanceHome(module: FinanceModule, onAsk: (String) -> Unit, classic: @Composable () -> Unit) {
    var reload by remember { mutableStateOf(0) }
    val status by produceState<FinanceLoad<FinanceStatus>>(FinanceLoad.Loading, module, reload) {
        value = FinanceLoad.Loading
        value = module.repo.status()
    }
    val loaded = status
    when {
        loaded is FinanceLoad.Loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            CircularProgressIndicator(color = BrainTheme.colors.t2, strokeWidth = 2.dp)
        }
        // the switch is off on this server: the classic page, with a note
        loaded is FinanceLoad.Unavailable && loaded.reason == FinanceReason.DISABLED -> Column(Modifier.fillMaxSize()) {
            androidx.compose.material3.Text(
                stringResource(Res.string.fin_legacy_note), style = BrainType.meta, color = BrainTheme.colors.t3,
                modifier = Modifier.padding(horizontal = Space.margin, vertical = Space.sm),
            )
            Box(Modifier.fillMaxWidth().weight(1f)) { classic() }
        }
        loaded is FinanceLoad.Unavailable -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            FinanceStateCard(loaded.reason, onRetry = { reload++ })
        }
        loaded is FinanceLoad.Ready && !loaded.data.isOn -> Column(Modifier.fillMaxSize()) {
            androidx.compose.material3.Text(
                stringResource(Res.string.fin_legacy_note), style = BrainType.meta, color = BrainTheme.colors.t3,
                modifier = Modifier.padding(horizontal = Space.margin, vertical = Space.sm),
            )
            Box(Modifier.fillMaxWidth().weight(1f)) { classic() }
        }
        else -> FinanceTabs(module, onAsk, householdVisible = module.demo || (loaded as? FinanceLoad.Ready)?.data?.householdVisible() == true)
    }
}

/** The three modes of the numbers: Wrapper is live; Native is announced and cannot be chosen yet. */
@Composable
internal fun FinanceTabs(module: FinanceModule, onAsk: (String) -> Unit, householdVisible: Boolean = false) {
    var native by rememberSaveable { mutableStateOf(false) }
    var tab by rememberSaveable { mutableStateOf(TAB_TODAY) }
    val tabLabels = mapOf(
        TAB_TODAY to stringResource(Res.string.fin_tab_today), TAB_PORTFOLIO to stringResource(Res.string.fin_tab_portfolio),
        TAB_BUDGET to stringResource(Res.string.fin_tab_budget), TAB_HOUSEHOLD to stringResource(Res.string.fin_tab_household),
    )
    // the Household section exists only when the server declares it (SPEC §917); a remembered tab the server no longer offers falls back to Today
    val tabs = if (householdVisible) listOf(TAB_TODAY, TAB_PORTFOLIO, TAB_BUDGET, TAB_HOUSEHOLD) else listOf(TAB_TODAY, TAB_PORTFOLIO, TAB_BUDGET)
    val shown = if (tab in tabs) tab else TAB_TODAY
    val wrapperLabel = stringResource(Res.string.fin_mode_wrapper)
    val nativeLabel = stringResource(Res.string.fin_mode_native)
    Column(Modifier.fillMaxSize()) {
        SectionHeader(stringResource(Res.string.fin_title))
        if (module.demo) {
            androidx.compose.material3.Text(
                stringResource(Res.string.fin_demo_notice), style = BrainType.meta, color = BrainTheme.colors.amber,
                modifier = Modifier.padding(horizontal = Space.margin, vertical = Space.xs),
            )
        }
        ChipRow(
            listOf(false, true), native,
            { if (it) nativeLabel else wrapperLabel },
            // Native is "coming soon": a tap on it changes nothing
            { picked -> if (picked == false) native = false },
            allLabel = null,
        )
        // the sections of Finance; a tap on the open one changes nothing
        ChipRow(tabs, shown, { tabLabels.getValue(it) }, { picked -> if (picked != null) tab = picked }, allLabel = null)
        when (shown) {
            TAB_HOUSEHOLD -> FinanceHouseholdScreen(module.household, onAsk, Modifier.weight(1f))
            TAB_PORTFOLIO -> FinancePortfolioScreen(module.portfolio, Modifier.weight(1f))
            TAB_BUDGET -> FinanceBudgetScreen(module.budget, module.repo, Modifier.weight(1f))
            else -> FinanceTodayScreen(module.today, onAsk, Modifier.weight(1f))
        }
    }
}

private const val TAB_TODAY = "today"
private const val TAB_PORTFOLIO = "portfolio"
private const val TAB_BUDGET = "budget"
private const val TAB_HOUSEHOLD = "household"
