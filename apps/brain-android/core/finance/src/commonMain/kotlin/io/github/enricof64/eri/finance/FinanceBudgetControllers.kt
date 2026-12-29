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
    /** The companies and participations: a third read, off on a server without them (the screen then shows nothing of it). */
    val entities: FinanceLoad<Entities> = FinanceLoad.Loading,
    /** The asset or debt whose detail is open (an id), or null for the lists. */
    val openAsset: String? = null,
    val openLiability: String? = null,
    /** The valuation history of [openAsset]; Loading until it arrives. */
    val valuations: FinanceLoad<AssetValuations> = FinanceLoad.Loading,
    /** The rental analysis of [openAsset], read only for a let property; Loading until it arrives. */
    val profit: FinanceLoad<AssetProfitability> = FinanceLoad.Loading,
    /** The cost and return of [openAsset], read for a property; Loading until it arrives. */
    val ret: FinanceLoad<AssetReturn> = FinanceLoad.Loading,
    /** A declared value being recorded: what the person typed was prepared (nothing written) and now waits for their yes. */
    val pendingValue: PreparedValue? = null,
    val busy: Boolean = false,
    val failure: EditFailure? = null,
    /** The input was not a valid amount or day (nothing was sent). */
    val inputError: BeniSheet.ValueCheck? = null,
    val saved: Boolean = false,
)

class BeniController(private val repo: FinanceRepository, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(BeniUi())
    val state: StateFlow<BeniUi> = _state.asStateFlow()
    private var jobs = emptyList<Job>()
    private var valuationsJob: Job? = null
    private var profitJob: Job? = null
    private var returnJob: Job? = null

    fun start() { if (_state.value.assets is FinanceLoad.Loading && jobs.isEmpty()) load() }
    fun reload() { _state.update { BeniUi(openAsset = it.openAsset, openLiability = it.openLiability) }; load(); _state.value.openAsset?.let(::loadValuations) }
    fun stop() { jobs.forEach { it.cancel() }; jobs = emptyList(); valuationsJob?.cancel(); valuationsJob = null; profitJob?.cancel(); profitJob = null; returnJob?.cancel(); returnJob = null }

    /** Opens one asset: its valuation history is read now (read only; nothing here writes). */
    fun openAsset(id: String) {
        _state.update { it.copy(openAsset = id, openLiability = null, valuations = FinanceLoad.Loading, profit = FinanceLoad.Loading, ret = FinanceLoad.Loading, pendingValue = null, failure = null, inputError = null, saved = false) }
        loadValuations(id)
        loadProfit(id)
        loadReturn(id)
    }
    fun openLiability(id: String) { _state.update { it.copy(openLiability = id, openAsset = null) } }
    fun close() { valuationsJob?.cancel(); valuationsJob = null; profitJob?.cancel(); profitJob = null; returnJob?.cancel(); returnJob = null; _state.update { it.copy(openAsset = null, openLiability = null, valuations = FinanceLoad.Loading, profit = FinanceLoad.Loading, ret = FinanceLoad.Loading, pendingValue = null, failure = null, inputError = null, saved = false) } }

    private fun loadValuations(id: String) {
        valuationsJob?.cancel()
        valuationsJob = scope.launch { val r = repo.assetValuations(id); _state.update { if (it.openAsset == id) it.copy(valuations = r) else it } }
    }

    /** The analysis of a let property only (the asset is looked up in the list already read); any other asset has none. */
    private fun loadProfit(id: String) {
        profitJob?.cancel()
        val asset = (_state.value.assets as? FinanceLoad.Ready<Assets>)?.data?.assets?.firstOrNull { it.id == id }
        if (asset == null || !BeniSheet.isLet(asset)) { _state.update { it.copy(profit = FinanceLoad.Unavailable(FinanceReason.NOT_FOUND)) }; return }
        profitJob = scope.launch { val r = repo.assetProfitability(id, BeniSheet.analysisFrom(asset)); _state.update { if (it.openAsset == id) it.copy(profit = r) else it } }
    }

    /** The cost and return of a property (any real estate); any other asset has none. */
    private fun loadReturn(id: String) {
        returnJob?.cancel()
        val asset = (_state.value.assets as? FinanceLoad.Ready<Assets>)?.data?.assets?.firstOrNull { it.id == id }
        if (asset == null || !BeniSheet.hasReturn(asset)) { _state.update { it.copy(ret = FinanceLoad.Unavailable(FinanceReason.NOT_FOUND)) }; return }
        returnJob = scope.launch { val r = repo.assetReturn(id); _state.update { if (it.openAsset == id) it.copy(ret = r) else it } }
    }

    /** Step one: check what was typed, then ask the server what would change. Nothing is written until [confirmValue]. */
    fun submitValue(input: BeniSheet.ValueInput) {
        val id = _state.value.openAsset ?: return
        when (val c = BeniSheet.check(input)) {
            is BeniSheet.ValueCheck.Ok -> {
                _state.update { it.copy(busy = true, failure = null, inputError = null, saved = false) }
                scope.launch {
                    when (val r = repo.prepareAssetValue(id, c)) {
                        is EditResult.Ok -> _state.update { it.copy(busy = false, pendingValue = r.value) }
                        is EditResult.Failed -> _state.update { it.copy(busy = false, failure = r.failure) }
                    }
                }
            }
            else -> _state.update { it.copy(inputError = c, failure = null, saved = false) }
        }
    }

    /** Step two, after the person said yes. A 409 (the asset moved) leaves the form to prepare again. */
    fun confirmValue() {
        val p = _state.value.pendingValue ?: return
        _state.update { it.copy(busy = true, failure = null) }
        scope.launch {
            when (val r = repo.writeAssetValue(p)) {
                is EditResult.Ok -> {
                    repo.forgetAll()
                    _state.update { it.copy(busy = false, pendingValue = null, saved = true) }
                    reload()
                    _state.update { it.copy(saved = true) }
                }
                is EditResult.Failed -> _state.update { it.copy(busy = false, pendingValue = if (r.failure == EditFailure.Stale) null else it.pendingValue, failure = r.failure) }
            }
        }
    }

    fun cancelValue() { _state.update { it.copy(pendingValue = null, failure = null, busy = false) } }
    fun dismissMessage() { _state.update { it.copy(failure = null, inputError = null, saved = false) } }

    private fun load() {
        jobs.forEach { it.cancel() }
        jobs = listOf(
            scope.launch { val r = repo.assets(); _state.update { it.copy(assets = r) }; _state.value.openAsset?.let { loadProfit(it); loadReturn(it) } },
            scope.launch { val r = repo.liabilities(); _state.update { it.copy(liabilities = r) } },
            scope.launch { val r = repo.entities(); _state.update { it.copy(entities = r) } },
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
