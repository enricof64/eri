// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

// State holders of the Beni, Split, envelope and net-worth-history screens (same shape as FinanceControllers.kt: one immutable state, one
// flow, events in, no platform code). The cash flow and spending screens use the existing BudgetController.

data class SplitUi(val split: FinanceLoad<HouseholdSplit> = FinanceLoad.Loading)

/** `household/split`, read only: the writes (post an expense, agree to a rule, settle up) are R-app 7 and go through approval cards. */
class SplitController(private val repo: FinanceRepository, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(SplitUi())
    val state: StateFlow<SplitUi> = _state.asStateFlow()
    private var job: Job? = null

    fun start() { if (_state.value.split is FinanceLoad.Loading && job == null) load() }
    fun reload() { _state.update { SplitUi() }; load() }
    fun stop() { job?.cancel(); job = null }

    private fun load() {
        job?.cancel()
        job = scope.launch { val r = repo.householdSplit(); _state.update { it.copy(split = r) } }
    }
}

data class BeniUi(
    val assets: FinanceLoad<Assets> = FinanceLoad.Loading,
    /** Debts are a second read: a failure there leaves the assets on screen. */
    val liabilities: FinanceLoad<Liabilities> = FinanceLoad.Loading,
)

class BeniController(private val repo: FinanceRepository, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(BeniUi())
    val state: StateFlow<BeniUi> = _state.asStateFlow()
    private var jobs = emptyList<Job>()

    fun start() { if (_state.value.assets is FinanceLoad.Loading && jobs.isEmpty()) load() }
    fun reload() { _state.update { BeniUi() }; load() }
    fun stop() { jobs.forEach { it.cancel() }; jobs = emptyList() }

    private fun load() {
        jobs.forEach { it.cancel() }
        jobs = listOf(
            scope.launch { val r = repo.assets(); _state.update { it.copy(assets = r) } },
            scope.launch { val r = repo.liabilities(); _state.update { it.copy(liabilities = r) } },
        )
    }
}

data class EnvelopesUi(val envelopes: FinanceLoad<EnvelopesStatus> = FinanceLoad.Loading)

/** The personal envelopes of the plan; only started when `status.capabilities.envelopes` is true. */
class EnvelopesController(private val repo: FinanceRepository, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(EnvelopesUi())
    val state: StateFlow<EnvelopesUi> = _state.asStateFlow()
    private var job: Job? = null

    fun start(month: String) { if (job == null) load(month) }
    fun reload(month: String) { _state.update { EnvelopesUi() }; load(month) }
    fun stop() { job?.cancel(); job = null }

    private fun load(month: String) {
        job?.cancel()
        job = scope.launch { val r = repo.envelopes(month); _state.update { it.copy(envelopes = r) } }
    }
}
