// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

// The state holder of the «Budget» tab (docs/dev/eri-finance-cashflow.md). Same shape as the other finance controllers: one immutable
// state, one flow, events in. A part of the layer that is off, or a route that answers 404, is HIDDEN (see [isHidden]), never an error.

/** True when a section has nothing to draw because the server does not offer it (a part is off, the route is gone): hide it, say nothing. */
fun FinanceLoad<*>.isHidden(): Boolean =
    this is FinanceLoad.Unavailable && (reason == FinanceReason.NOT_FOUND || reason == FinanceReason.DISABLED)

/** An edit the person asked for, prepared and waiting for their confirmation: [prepared] carries the server's preview and revision. */
data class PendingEdit(val edit: CashflowEdit, val prepared: PlanPrepared)

data class CashflowUi(
    val status: FinanceLoad<CashflowStatus> = FinanceLoad.Loading,
    val spendable: FinanceLoad<Spendable> = FinanceLoad.Loading,
    val envelopes: FinanceLoad<EnvelopesStatus> = FinanceLoad.Loading,
    /** CF8: the Allocation editor's read; hidden (NOT_FOUND) while its part or the envelopes are off, and the screen keeps the read-only card. */
    val allocation: FinanceLoad<MonthAllocation> = FinanceLoad.Loading,
    /** CF9: the monthly report over [reportMonths] months. */
    val report: FinanceLoad<MonthReport> = FinanceLoad.Loading,
    val reportMonths: Int = 12,
    val forecast: FinanceLoad<Forecast> = FinanceLoad.Loading,
    val days: Int = 60,
    val reserves: FinanceLoad<Reserves> = FinanceLoad.Loading,
    val recurring: FinanceLoad<RecurringQueue> = FinanceLoad.Loading,
    val occurrences: FinanceLoad<Occurrences> = FinanceLoad.Loading,
    val roles: FinanceLoad<CashflowRoles> = FinanceLoad.Loading,
    val transfers: FinanceLoad<CashflowTransfers> = FinanceLoad.Loading,
    /** The person's accounts, for the names of those that have no role yet (the roles route lists them by id only). */
    val accounts: FinanceLoad<Accounts> = FinanceLoad.Loading,
    /** The edit waiting for «Confirm», if any. */
    val pending: PendingEdit? = null,
    val busy: Boolean = false,
    /** Why the last prepare or write did not go through; cleared by the next one. */
    val failure: EditFailure? = null,
    /** Counts the edits that went through, so a screen can say «saved» once per edit. */
    val saved: Int = 0,
)

/**
 * Reads `cashflow/status` first and then only the routes whose part is on (`plan`, `forecast`, `reserves`, `roles`). Edits are two steps and never
 * optimistic: [propose] prepares (the server validates and previews, nothing is written), [confirm] writes with the revision of the prepare and then
 * reads everything again. A 409 prepares the same edit again and shows its new preview; a 403 means this person confirms plan changes from the chat.
 */
class CashflowController(private val repo: FinanceRepository, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(CashflowUi())
    val state: StateFlow<CashflowUi> = _state.asStateFlow()
    private var job: Job? = null
    private var withEnvelopes = false

    /** The forecast is read only once the «Cash and year» view asks for it ([wantForecast]); the month view never shows it. */
    private var forecastWanted = false

    /** Called by the cash view when it is on screen: reads the forecast (if its part is on and it was not read yet). A no-op after the first call. */
    fun wantForecast() {
        if (forecastWanted) return
        forecastWanted = true
        val st = (_state.value.status as? FinanceLoad.Ready<CashflowStatus>)?.data ?: return
        if (st.has(CashflowStatus.FORECAST) && _state.value.forecast is FinanceLoad.Loading) {
            val d = _state.value.days
            scope.launch { val r = repo.forecast(d); _state.update { if (it.days == d) it.copy(forecast = r) else it } }
        }
    }

    /** [envelopes]: also read the envelopes (the status says `envelopes` is on) for the allocation card. */
    fun start(envelopes: Boolean = false) {
        withEnvelopes = envelopes
        if (_state.value.status is FinanceLoad.Loading && job == null) load()
    }

    fun reload() { job?.cancel(); _state.update { it.copy(status = FinanceLoad.Loading) }; load() }

    /** Reads everything again WITHOUT blanking the screen: the old figures stay until each new read lands (after an edit the zone must not flash or scroll away). */
    fun refresh() { job?.cancel(); load() }
    fun stop() { job?.cancel(); job = null }

    /** The horizon of the forecast chart (30, 60 or 90 days); reads only the forecast again. */
    fun setDays(days: Int) {
        val d = days.coerceIn(7, 120)
        if (d == _state.value.days) return
        _state.update { it.copy(days = d, forecast = FinanceLoad.Loading) }
        scope.launch { val r = repo.forecast(d); _state.update { if (it.days == d) it.copy(forecast = r) else it } }
    }

    /** The window of the monthly report (6, 12 or 24 months); reads only the report again. */
    fun setReportMonths(months: Int) {
        val m = months.coerceIn(1, 24)
        if (m == _state.value.reportMonths) return
        _state.update { it.copy(reportMonths = m, report = FinanceLoad.Loading) }
        scope.launch { val r = repo.monthReport(m); _state.update { if (it.reportMonths == m) it.copy(report = r) else it } }
    }

    private fun load() {
        job?.cancel()
        job = scope.launch {
            val st = repo.cashflowStatus()
            _state.update { it.copy(status = st) }
            val parts = (st as? FinanceLoad.Ready<CashflowStatus>)?.data
            val off = FinanceLoad.Unavailable(FinanceReason.NOT_FOUND, "part_off")
            if (parts == null) {
                // no status, no layer: everything stays hidden and the tab shows the plain Flussi
                _state.update { it.copy(spendable = off, envelopes = off, allocation = off, report = off, forecast = off, reserves = off, recurring = off, occurrences = off, roles = off, transfers = off, accounts = off) }
                return@launch
            }
            val days = _state.value.days
            val reportMonths = _state.value.reportMonths
            val jobs = listOf(
                launchPart(parts.has(CashflowStatus.PLAN), { repo.spendable() }) { s, r -> s.copy(spendable = r) },
                launchPart(parts.has(CashflowStatus.PLAN) && withEnvelopes, { repo.envelopes("") }) { s, r -> s.copy(envelopes = r) },
                launchPart(parts.has(CashflowStatus.PLAN) && withEnvelopes, { repo.monthAllocation() }) { s, r -> s.copy(allocation = r) },
                launchPart(parts.has(CashflowStatus.PLAN), { repo.monthReport(reportMonths) }) { s, r -> s.copy(report = r) },
                // lazy: an on part stays «loading» until the cash view asks ([wantForecast]); an off part is hidden at once
                launchPart(parts.has(CashflowStatus.FORECAST), { repo.forecast(days) }, lazy = !forecastWanted) { s, r -> s.copy(forecast = r) },
                launchPart(parts.has(CashflowStatus.RESERVES), { repo.cashReserves() }) { s, r -> s.copy(reserves = r) },
                launchPart(parts.has(CashflowStatus.RESERVES), { repo.recurringQueue() }) { s, r -> s.copy(recurring = r) },
                launchPart(parts.has(CashflowStatus.RESERVES), { repo.occurrences() }) { s, r -> s.copy(occurrences = r) },
                launchPart(parts.has(CashflowStatus.ROLES), { repo.cashflowRoles() }) { s, r -> s.copy(roles = r) },
                launchPart(parts.has(CashflowStatus.ROLES), { repo.cashflowTransfers() }) { s, r -> s.copy(transfers = r) },
                launchPart(parts.has(CashflowStatus.ROLES), { repo.accounts() }) { s, r -> s.copy(accounts = r) },
            )
            jobs.forEach { it.join() }
        }
    }

    private fun <T> kotlinx.coroutines.CoroutineScope.launchPart(
        on: Boolean,
        read: suspend () -> FinanceLoad<T>,
        lazy: Boolean = false,
        set: (CashflowUi, FinanceLoad<T>) -> CashflowUi,
    ): Job = launch {
        if (on && lazy) return@launch
        val r = if (on) read() else FinanceLoad.Unavailable(FinanceReason.NOT_FOUND, "part_off")
        _state.update { set(it, r) }
    }

    // ── edits ──

    /** Prepares [edit]: on success the screen shows [CashflowUi.pending] with the server's preview and asks the person to confirm. */
    fun propose(edit: CashflowEdit) {
        if (_state.value.busy) return
        _state.update { it.copy(busy = true, failure = null, pending = null) }
        scope.launch { prepare(edit) }
    }

    private suspend fun prepare(edit: CashflowEdit) {
        when (val r = repo.prepareEdit(edit)) {
            is EditResult.Ok -> _state.update { it.copy(busy = false, pending = PendingEdit(edit, r.value), failure = null) }
            is EditResult.Failed -> _state.update { it.copy(busy = false, pending = null, failure = r.failure) }
        }
    }

    fun cancel() { _state.update { it.copy(pending = null, failure = null) } }
    fun dismissFailure() { _state.update { it.copy(failure = null) } }

    /** Writes the pending edit. Nothing changes on screen until the server says so; then everything is read again. */
    fun confirm() {
        val p = _state.value.pending ?: return
        if (_state.value.busy) return
        _state.update { it.copy(busy = true, failure = null) }
        scope.launch {
            when (val r = repo.writeEdit(p.edit, p.prepared)) {
                is EditResult.Ok -> {
                    _state.update { it.copy(busy = false, pending = null, saved = it.saved + 1) }
                    refresh()
                }
                is EditResult.Failed -> if (r.failure == EditFailure.Stale) {
                    // the data moved since the preview: prepare the same edit again, the person sees what it would do NOW
                    _state.update { it.copy(failure = EditFailure.Stale) }
                    val again = repo.prepareEdit(p.edit)
                    _state.update {
                        when (again) {
                            is EditResult.Ok -> it.copy(busy = false, pending = PendingEdit(p.edit, again.value))
                            is EditResult.Failed -> it.copy(busy = false, pending = null, failure = again.failure)
                        }
                    }
                } else {
                    _state.update { it.copy(busy = false, pending = null, failure = r.failure) }
                }
            }
        }
    }
}
