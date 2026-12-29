// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

// The state holders of the finance screens: one immutable UI state, one flow, events in, no platform code (the same shape as the
// other shared controllers, for example AgendaController). The Compose screens of Android and iOS only render these states.

/** Reads [block] in [scope], keeping one job per slot so a newer read of the same slot cancels the older one. */
private class Slots(private val scope: CoroutineScope) {
    private val jobs = HashMap<String, Job>()
    fun run(slot: String, block: suspend () -> Unit) {
        jobs[slot]?.cancel()
        jobs[slot] = scope.launch { block() }
    }

    fun cancel(slot: String) { jobs.remove(slot)?.cancel() }

    fun cancelAll() { jobs.values.forEach { it.cancel() }; jobs.clear() }
}

// ── Today ──────────────────────────────────────────────────────────────────

data class TodayUi(
    /** One of [FINANCE_PERIODS]. */
    val period: String = "1M",
    /** `total`, `net` or `financial`: the total the headline shows (each with its own basis). */
    val view: String = "net",
    val overview: FinanceLoad<Overview> = FinanceLoad.Loading,
) {
    /** The total line of the chosen view, from the loaded overview (null while loading or when the provider has none). */
    val headline: TotalLine? get() = (overview as? FinanceLoad.Ready<Overview>)?.data?.netWorth?.total(view)
}

class TodayController(private val repo: FinanceRepository, scope: CoroutineScope) {
    private val slots = Slots(scope)
    private val _state = MutableStateFlow(TodayUi())
    val state: StateFlow<TodayUi> = _state.asStateFlow()

    fun start() { if (_state.value.overview is FinanceLoad.Loading) load() }
    fun reload() { _state.update { it.copy(overview = FinanceLoad.Loading) }; load() }

    fun setPeriod(period: String) {
        if (period !in FINANCE_PERIODS || period == _state.value.period) return
        _state.update { it.copy(period = period, overview = FinanceLoad.Loading) }
        load()
    }

    /** Changing the view needs no new read: the overview carries the three totals. */
    fun setView(view: String) {
        if (view in VIEWS) _state.update { it.copy(view = view) }
    }

    fun stop() = slots.cancelAll()

    private fun load() {
        val period = _state.value.period
        slots.run("overview") {
            val r = repo.overview(period)
            _state.update { if (it.period == period) it.copy(overview = r) else it }
        }
    }

    companion object {
        val VIEWS: List<String> = listOf("total", "net", "financial")
    }
}

// ── Portfolio ──────────────────────────────────────────────────────────────

/** The open account of the Portfolio screen: an investment account (positions, returns, movements) or a bank account (transactions). */
data class AccountDetailUi(
    val accountId: String,
    /** `investment` or `bank`: decides which of the two reads below is used. */
    val kind: String,
    val period: String = "ALL",
    val filter: BankFilter = BankFilter(),
    val investment: FinanceLoad<InvestmentAccount> = FinanceLoad.Loading,
    val bank: FinanceLoad<BankAccount> = FinanceLoad.Loading,
)

data class PortfolioUi(
    /** `asset`, `type`, `class`, `currency`, `region` or `sector`. */
    val dimension: String = "class",
    val accounts: FinanceLoad<Accounts> = FinanceLoad.Loading,
    val allocation: FinanceLoad<Allocation> = FinanceLoad.Loading,
    val detail: AccountDetailUi? = null,
)

class PortfolioController(private val repo: FinanceRepository, scope: CoroutineScope) {
    private val slots = Slots(scope)
    private val _state = MutableStateFlow(PortfolioUi())
    val state: StateFlow<PortfolioUi> = _state.asStateFlow()

    fun start() {
        if (_state.value.accounts is FinanceLoad.Loading) loadAccounts()
        if (_state.value.allocation is FinanceLoad.Loading) loadAllocation()
    }

    fun reload() {
        _state.update { it.copy(accounts = FinanceLoad.Loading, allocation = FinanceLoad.Loading) }
        loadAccounts(); loadAllocation()
        _state.value.detail?.let { loadDetail() }
    }

    fun setDimension(d: String) {
        if (d == _state.value.dimension) return
        _state.update { it.copy(dimension = d, allocation = FinanceLoad.Loading) }
        loadAllocation()
    }

    /** Opens an account. Only investment and bank accounts have a detail; the other kinds (loan, savings, other) stay on the list. */
    fun open(account: AccountSummary) {
        val kind = when (account.kind) {
            "investment" -> "investment"
            "bank" -> "bank"
            else -> return
        }
        _state.update { it.copy(detail = AccountDetailUi(accountId = account.id, kind = kind)) }
        loadDetail()
    }

    fun close() { slots.cancelAll(); _state.update { it.copy(detail = null) } }

    fun setPeriod(period: String) {
        val d = _state.value.detail ?: return
        if (d.kind != "investment" || period !in FINANCE_PERIODS) return
        _state.update { it.copy(detail = d.copy(period = period, investment = FinanceLoad.Loading)) }
        loadDetail()
    }

    /** The search of a bank account: typing, the category chip and the in/out toggle all go through here. */
    fun setFilter(filter: BankFilter) {
        val d = _state.value.detail ?: return
        if (d.kind != "bank") return
        _state.update { it.copy(detail = d.copy(filter = filter, bank = FinanceLoad.Loading)) }
        loadDetail()
    }

    fun stop() = slots.cancelAll()

    private fun loadAccounts() = slots.run("accounts") {
        val r = repo.accounts()
        _state.update { it.copy(accounts = r) }
    }

    private fun loadAllocation() {
        val dim = _state.value.dimension
        slots.run("allocation") {
            val r = repo.allocation(dim)
            _state.update { if (it.dimension == dim) it.copy(allocation = r) else it }
        }
    }

    private fun loadDetail() {
        val d = _state.value.detail ?: return
        slots.run("detail") {
            if (d.kind == "investment") {
                val r = repo.investment(d.accountId, d.period)
                _state.update { s -> s.detail?.takeIf { it.accountId == d.accountId && it.period == d.period }?.let { s.copy(detail = it.copy(investment = r)) } ?: s }
            } else {
                val r = repo.bank(d.accountId, d.filter)
                _state.update { s -> s.detail?.takeIf { it.accountId == d.accountId && it.filter == d.filter }?.let { s.copy(detail = it.copy(bank = r)) } ?: s }
            }
        }
    }
}

// ── Budget ─────────────────────────────────────────────────────────────────

/** The four views of the Budget screen. */
enum class BudgetTab { OVERVIEW, CATEGORIES, FLOWS, RECURRING }

data class BudgetUi(
    val tab: BudgetTab = BudgetTab.OVERVIEW,
    /** `YYYY-MM`; empty = the server's current month. */
    val month: String = "",
    val budget: FinanceLoad<Budget> = FinanceLoad.Loading,
    val cashflow: FinanceLoad<Cashflow> = FinanceLoad.Loading,
    val categories: FinanceLoad<Categories> = FinanceLoad.Loading,
    val sankey: FinanceLoad<Sankey> = FinanceLoad.Loading,
    val recurring: FinanceLoad<Recurring> = FinanceLoad.Loading,
    /** The category opened for its transactions (drill-down), or null. */
    val category: String? = null,
    /** The expense movements of [category] in the shown month; [FinanceLoad.Loading] until read. */
    val drill: FinanceLoad<List<FinanceTransaction>> = FinanceLoad.Loading,
)

/** Reads only what the open tab needs; a tab already loaded is not read again until [reload]. */
class BudgetController(private val repo: FinanceRepository, scope: CoroutineScope) {
    private val slots = Slots(scope)
    private val _state = MutableStateFlow(BudgetUi())
    val state: StateFlow<BudgetUi> = _state.asStateFlow()

    fun start() = loadTab(force = false)

    fun reload() {
        _state.update { it.copy(budget = FinanceLoad.Loading, cashflow = FinanceLoad.Loading, categories = FinanceLoad.Loading, sankey = FinanceLoad.Loading, recurring = FinanceLoad.Loading) }
        loadTab(force = true)
    }

    fun setTab(tab: BudgetTab) { slots.cancel("drill"); _state.update { it.copy(tab = tab, category = null, drill = FinanceLoad.Loading) }; loadTab(force = false) }

    /** A month `YYYY-MM`: the month-bound reads are made again. */
    fun setMonth(month: String) {
        if (month == _state.value.month) return
        slots.cancel("drill")
        _state.update { it.copy(month = month, budget = FinanceLoad.Loading, cashflow = FinanceLoad.Loading, categories = FinanceLoad.Loading, sankey = FinanceLoad.Loading, category = null, drill = FinanceLoad.Loading) }
        loadTab(force = true)
    }

    /** A category opens its movements (read from the bank accounts, for the shown month); null closes them. */
    fun openCategory(category: String?) {
        _state.update { it.copy(category = category, drill = FinanceLoad.Loading) }
        if (category == null) { slots.cancel("drill"); return }
        val r = range()
        slots.run("drill") { val x = repo.categoryMovements(category, r); _state.update { if (it.category == category) it.copy(drill = x) else it } }
    }

    fun stop() = slots.cancelAll()

    private fun range(): DateRange {
        val m = _state.value.month
        val end = FinanceDates.monthEnd(m) ?: return DateRange()
        return DateRange(from = "$m-01", to = end)
    }

    /** The cash-flow chart shows the six months that end with the chosen one; with no month chosen the server's own default applies. */
    private fun flowRange(): DateRange {
        val m = _state.value.month
        val start = FinanceDates.shiftMonth(m, -5) ?: return DateRange()
        val end = FinanceDates.monthEnd(m) ?: return DateRange()
        return DateRange(from = "$start-01", to = end)
    }

    private fun loadTab(force: Boolean) {
        val s = _state.value
        val r = range()
        when (s.tab) {
            BudgetTab.OVERVIEW -> {
                if (force || s.budget is FinanceLoad.Loading) slots.run("budget") { val x = repo.budget(s.month); _state.update { it.copy(budget = x) } }
                if (force || s.cashflow is FinanceLoad.Loading) slots.run("cashflow") { val x = repo.cashflow(flowRange()); _state.update { it.copy(cashflow = x) } }
            }
            BudgetTab.CATEGORIES ->
                if (force || s.categories is FinanceLoad.Loading) slots.run("categories") { val x = repo.categories(r); _state.update { it.copy(categories = x) } }
            BudgetTab.FLOWS ->
                if (force || s.sankey is FinanceLoad.Loading) slots.run("sankey") { val x = repo.sankey(r); _state.update { it.copy(sankey = x) } }
            BudgetTab.RECURRING ->
                if (force || s.recurring is FinanceLoad.Loading) slots.run("recurring") { val x = repo.recurring(); _state.update { it.copy(recurring = x) } }
        }
    }
}

// ── Household (SPEC §923) ──────────────────────────────────────────────────

data class HouseholdUi(
    val household: FinanceLoad<Household> = FinanceLoad.Loading,
    /** The sharing switch is being written: it cannot be pressed again until the server has answered. */
    val saving: Boolean = false,
    /** The last write failed: nothing changed, the screen says so next to the switch. */
    val saveFailed: Boolean = false,
)

/**
 * The state of the Household screen. The switch is never optimistic and never queued: [setSharing] writes only when the household on
 * screen is a fresh answer of the server (not the offline copy), and what is drawn afterwards is the household the server answered with.
 */
class HouseholdController(private val repo: FinanceRepository, scope: CoroutineScope) {
    private val slots = Slots(scope)
    private val _state = MutableStateFlow(HouseholdUi())
    val state: StateFlow<HouseholdUi> = _state.asStateFlow()

    fun start() { if (_state.value.household is FinanceLoad.Loading) load() }
    fun reload() { _state.update { it.copy(household = FinanceLoad.Loading, saveFailed = false) }; load() }

    fun setSharing(include: Boolean) {
        val s = _state.value
        val now = s.household as? FinanceLoad.Ready ?: return
        if (s.saving || now.offline != null || now.data.mySharing == include) return
        _state.update { it.copy(saving = true, saveFailed = false) }
        slots.run("consent") {
            try {
                val r = repo.setHouseholdSharing(include)
                _state.update { if (r is FinanceLoad.Ready) it.copy(household = r, saving = false) else it.copy(saving = false, saveFailed = true) }
            } finally {
                // a cancelled write must not leave the switch locked
                _state.update { it.copy(saving = false) }
            }
        }
    }

    fun stop() = slots.cancelAll()

    private fun load() = slots.run("household") {
        val r = repo.household()
        _state.update { it.copy(household = r) }
    }
}
