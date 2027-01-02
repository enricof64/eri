// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.launch
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.finance.AccountSummary
import io.github.enricof64.eri.finance.FinanceSection
import io.github.enricof64.eri.finance.FinanceStatus
import io.github.enricof64.eri.finance.FinanceTab
import io.github.enricof64.eri.finance.cashflowEditable
import io.github.enricof64.eri.finance.CashTabMode
import io.github.enricof64.eri.finance.cashTabMode
import io.github.enricof64.eri.finance.affordabilityVisible
import io.github.enricof64.eri.finance.envelopesVisible
import io.github.enricof64.eri.finance.rulesVisible
import io.github.enricof64.eri.finance.subscriptionsVisible
import io.github.enricof64.eri.finance.visibleTabs
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

@Composable
private fun tabLabel(tab: FinanceTab, budgetOn: Boolean): String = stringResource(
    when (tab) {
        FinanceTab.OVERVIEW -> Res.string.tab_overview
        FinanceTab.CASHFLOW -> if (budgetOn) Res.string.bg_tab_budget else Res.string.tab_cashflow
        FinanceTab.SPENDING -> Res.string.tab_spending
        FinanceTab.PLAN -> Res.string.tab_plan
        FinanceTab.INVESTMENTS -> Res.string.tab_investments
        FinanceTab.BENI -> Res.string.tab_beni
        FinanceTab.TOTALS -> Res.string.tab_totals
        FinanceTab.SPLIT -> Res.string.tab_split
    },
)

/**
 * The tabs of one scope. Each tab body is an independent composable that takes only the [FinanceSession], so a redesign restyles or
 * replaces one screen without touching the others; the list of tabs comes from the server's capabilities ([visibleTabs]).
 */
@Composable
internal fun TabsHost(session: FinanceSession, status: FinanceStatus?, scope: FinanceSection, dest: FinanceDest, onOpenAccount: (AccountSummary) -> Unit,
    backHandler: @Composable (enabled: Boolean, onBack: () -> Unit) -> Unit = { _, _ -> }, listState: LazyListState? = null, onGoto: (FinanceTab) -> Unit = {}) {
    // the cash-flow layer is on (or the demo): the Cashflow tab becomes Budget, with Flows kept inside it, and the Plan lives in Budget too. Off: the tab is the existing Flows screen, unchanged.
    val budgetOn = cashTabMode(status, scope, session.demo) == CashTabMode.BUDGET
    // the bottom bar picks the destination; the tabs inside it (at most one segmented control) are what is left of the old tab strip
    val all = visibleTabs(status, scope, demo = session.demo)
    val tabs = FinanceNav.tabsOf(dest, all, budgetOn).ifEmpty { listOf(all.first()) }
    val investTab = FinanceTab.INVESTMENTS in all
    var sel by rememberSaveable(scope.name, dest.name) { mutableStateOf(tabs.first().name) }
    val current = tabs.firstOrNull { it.name == sel } ?: tabs.first()
    val toTop = rememberCoroutineScope()   // another tab of the same destination starts at its top
    Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        if (tabs.size > 1) Segmented(tabs, current, { tabLabel(it, budgetOn) }, { sel = it.name; listState?.let { st -> toTop.launch { st.scrollToItem(0) } } }, Modifier.fillMaxWidth())
        when (current) {
            FinanceTab.OVERVIEW -> HomeScreen(session, onOpenAccount, hideInvestmentAccounts = investTab, extra = { NetWorthHistoryCard(session); OverviewCards(session, investmentsTab = investTab, onOpenInvestments = { onGoto(FinanceTab.INVESTMENTS) }) })
            FinanceTab.CASHFLOW -> {
                val envelopes = session.demo || status?.envelopesVisible() == true
                if (budgetOn) BudgetZone(session, envelopes, editable = session.demo || status?.cashflowEditable() == true)
                else CashflowScreen(session, envelopes)
            }
            FinanceTab.SPENDING -> SpendingScreen(session)
            FinanceTab.INVESTMENTS -> InvestmentsScreen(session, onOpenAccount)
            FinanceTab.PLAN -> PlanScreen(
                session,
                backHandler = backHandler,
                subs = session.demo || status?.subscriptionsVisible() == true,
                afford = session.demo || status?.affordabilityVisible() == true,
                rules = session.demo || status?.rulesVisible() == true,
            )
            FinanceTab.BENI -> BeniScreen(session, backHandler)
            FinanceTab.TOTALS -> FamilyScreen(session)
            FinanceTab.SPLIT -> SplitScreen(session)
        }
    }
}
