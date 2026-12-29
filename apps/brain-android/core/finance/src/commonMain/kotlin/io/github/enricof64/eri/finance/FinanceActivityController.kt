// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** The state of the «Activities» screen: the list, the chosen activity's books and plan, and the month's report per role. */
data class ActivityUi(
    val list: FinanceLoad<Activities> = FinanceLoad.Loading,
    /** The activity shown; null until the list is read (then the first one). */
    val selected: Int? = null,
    val ledger: FinanceLoad<ActivityLedger> = FinanceLoad.Loading,
    val plan: FinanceLoad<ActivityPlan> = FinanceLoad.Loading,
    val report: FinanceLoad<RoleReport> = FinanceLoad.Loading,
) {
    val current: ActivitySummary? get() = (list as? FinanceLoad.Ready<Activities>)?.data?.activities?.firstOrNull { it.id == selected }
}

/** Read only. A read that the server does not offer (part off, route gone) comes back as a hidden state ([isHidden]); the screen says so in one line. */
class ActivityController(private val repo: FinanceRepository, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(ActivityUi())
    val state: StateFlow<ActivityUi> = _state.asStateFlow()
    private var job: Job? = null
    private var detailJob: Job? = null

    fun start() { if (_state.value.list is FinanceLoad.Loading && job == null) load() }
    fun reload() { _state.value = ActivityUi(selected = _state.value.selected); load() }
    fun stop() { job?.cancel(); detailJob?.cancel(); job = null; detailJob = null }

    /** Chooses another activity: only its own books and plan are read again. */
    fun select(id: Int) {
        if (id == _state.value.selected) return
        _state.update { it.copy(selected = id, ledger = FinanceLoad.Loading, plan = FinanceLoad.Loading) }
        loadDetail(id)
    }

    private fun load() {
        job?.cancel()
        job = scope.launch {
            val reportJob = launch { val r = repo.roleReport(); _state.update { it.copy(report = r) } }
            val list = repo.activities()
            val items = (list as? FinanceLoad.Ready<Activities>)?.data?.activities.orEmpty()
            val keep = _state.value.selected
            val chosen = (items.firstOrNull { it.id == keep } ?: items.firstOrNull())?.id
            _state.update { it.copy(list = list, selected = chosen) }
            if (chosen != null) loadDetail(chosen)
            reportJob.join()
        }
    }

    private fun loadDetail(id: Int) {
        detailJob?.cancel()
        detailJob = scope.launch {
            val ledger = launch { val r = repo.activityLedger(id); _state.update { if (it.selected == id) it.copy(ledger = r) else it } }
            val plan = launch { val r = repo.activityPlan(id); _state.update { if (it.selected == id) it.copy(plan = r) else it } }
            ledger.join(); plan.join()
        }
    }
}
