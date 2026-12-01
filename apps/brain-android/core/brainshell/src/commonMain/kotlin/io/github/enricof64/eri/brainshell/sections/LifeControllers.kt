// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.model.SystemStatus
import io.github.enricof64.eri.today.UiError
import io.github.enricof64.eri.today.withUiTimeout
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** The chart periods of Finanza: the days asked of the server. */
enum class FinancePeriod(val days: Int) { M1(31), M3(92), M6(183), Y1(366), Y2(731) }

/** Days of health history asked of the server (the trend cards plot all of them, the week bars the last seven). */
const val HEALTH_DAYS = 60

data class FinanceUi(val period: FinancePeriod = FinancePeriod.M6, val data: Load<Finance> = Load.Loading)

/** Finanza: the net worth for a period; one answer is kept per period so going back and forth does not reload (SPEC 601). */
class FinanceController(private val backend: LifeBackend, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(FinanceUi())
    val state: StateFlow<FinanceUi> = _state.asStateFlow()
    private val cache = HashMap<FinancePeriod, Finance>()
    private var job: Job? = null
    private var started = false

    /** The first load; once (a screen that comes back finds what it left). */
    fun start() {
        if (started) return
        started = true
        reload()
    }

    /** Another profile: the data is another person's. */
    fun reset() {
        job?.cancel()
        started = true
        cache.clear()
        _state.value = FinanceUi()
        reload()
    }

    /** Fixed sample data, no server (the design gallery and the screenshots). */
    fun preview(f: Finance) {
        job?.cancel()
        _state.update { it.copy(data = Load.Loaded(f)) }
    }

    fun setPeriod(p: FinancePeriod) {
        _state.update { it.copy(period = p) }
        cache[p]?.let { c -> _state.update { it.copy(data = Load.Loaded(c)) }; return }
        reload()
    }

    fun reload() {
        job?.cancel()
        val p = _state.value.period
        _state.update { s -> s.copy(data = (s.data as? Load.Loaded)?.copy(refreshing = true, refreshError = null) ?: Load.Loading) }
        job = scope.launch {
            try {
                val f = withUiTimeout { backend.finance(p.days) }
                cache[p] = f
                _state.update { it.copy(data = Load.Loaded(f)) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val kind = UiError.classify(e)
                _state.update { s ->
                    val cur = s.data
                    s.copy(data = if (cur is Load.Loaded) cur.copy(refreshing = false, refreshError = kind) else Load.Failed(kind))
                }
            }
        }
    }
}

/** Salute: the latest scores and the series behind them. */
class HealthController(private val backend: LifeBackend, scope: CoroutineScope) {
    private val loader = Loader(scope) { backend.health(HEALTH_DAYS) }
    val state: StateFlow<Load<Health>> = loader.state
    private var started = false

    fun start() {
        if (started) return
        started = true
        loader.refresh()
    }

    fun reset() { started = true; loader.reset() }
    fun reload() = loader.refresh()
    fun preview(h: Health) = loader.preview(h)
}

/** Sistema: the services and connectors, and (quietly, a card that is simply missing when it fails) the links and features. */
class SystemController(private val backend: LifeBackend, private val scope: CoroutineScope) {
    private val loader = Loader(scope) { backend.system() }
    val state: StateFlow<Load<SystemStatus>> = loader.state
    private val _integrations = MutableStateFlow<Integrations?>(null)
    val integrations: StateFlow<Integrations?> = _integrations.asStateFlow()
    private var started = false

    fun start() {
        if (started) return
        started = true
        reload()
    }

    fun reset() {
        started = true
        _integrations.value = null
        loader.reset()
        loadIntegrations()
    }

    fun reload() {
        loader.refresh()
        loadIntegrations()
    }

    private fun loadIntegrations() {
        scope.launch {
            try {
                _integrations.value = withUiTimeout { backend.integrations() }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                _integrations.value = null
            }
        }
    }

    fun preview(s: SystemStatus, i: Integrations? = null) {
        loader.preview(s)
        if (i != null) _integrations.value = i
    }
}
