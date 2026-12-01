// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.today.full

import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.CurrentLocation
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.TaskUpdate
import io.github.enricof64.eri.shared.model.Today
import io.github.enricof64.eri.shared.model.Weather
import io.github.enricof64.eri.shared.needsyou.NeedsYou
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.today.Extra
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/**
 * The «Oggi» of ERI Brain on Android, built on `GET /v1/today` (the sections isolated by the server, each with its own error)
 * and on the cards that load beside it. It is NOT the iOS state holder ([io.github.enricof64.eri.today.TodayController], which
 * reads `/v1/agenda/widget`): the two payloads differ and neither contains the other (SPEC 551.2).
 */
sealed interface TodayUi {
    data object Loading : TodayUi

    /** [refreshError]: the last refresh failed, the old day stays on screen. */
    data class Loaded(val today: Today, val refreshing: Boolean = false, val refreshError: String? = null) : TodayUi

    /** Nothing to show: [auth] = the token is not accepted (a different title), [message] = what the server or the network said. */
    data class Failed(val auth: Boolean, val message: String) : TodayUi
}

/** The cards under the day: each loads and fails for itself (see [Extra]). */
data class TodayExtras(
    val weather: Extra<Weather> = Extra(),
    val finance: Extra<Finance> = Extra(),
    val health: Extra<Health> = Extra(),
    val location: Extra<CurrentLocation> = Extra(),
    val notifications: Extra<InboxPage> = Extra(),
    /** «Needs you» (brain-assist SPEC §421): hidden when the server does not offer it (404/403). */
    val needsYou: Extra<NeedsYou> = Extra(),
)

/**
 * State of the full Oggi. One per host screen; [scope] is the host's (a `viewModelScope` on Android).
 * [describe] turns a server failure into the sentence the person reads (the host owns that wording, it is localized there);
 * [language] is the phone's language for the titles of the «Needs you» card; [onWeather] sees every forecast read from the
 * server (the host keeps it for the offline Assist: «che tempo fa?» without a network).
 */
class TodayFullController(
    private val scope: CoroutineScope,
    private val services: BrainServices,
    private val describe: (BrainApiException) -> String,
    private val language: () -> String? = { null },
    private val onWeather: (Weather) -> Unit = {},
) {
    private val _state = MutableStateFlow<TodayUi>(TodayUi.Loading)
    val state: StateFlow<TodayUi> = _state.asStateFlow()
    private val _extras = MutableStateFlow(TodayExtras())
    val extras: StateFlow<TodayExtras> = _extras.asStateFlow()
    private var job: Job? = null
    private var extrasJob: Job? = null

    // declared before init {}: the first load runs synchronously from it
    private var frozen = false
    private val _doneTasks = MutableStateFlow<Set<String>>(emptySet())

    /** Tasks ticked on Oggi (the check answers at once, the server after; a refresh drops them). */
    val doneTasks: StateFlow<Set<String>> = _doneTasks.asStateFlow()
    private val _taskError = MutableStateFlow<String?>(null)
    val taskError: StateFlow<String?> = _taskError.asStateFlow()

    init {
        scope.launch {
            services.profiles.state.map { it.active?.id }.distinctUntilChanged().collect { load(fresh = true) }
        }
    }

    fun refresh() = load(fresh = false)

    /** Oggi's round checkbox: completes (or reopens) [t] on the server; reverts if that fails. */
    fun toggleTask(t: BrainTask) {
        val done = t.id !in _doneTasks.value
        _doneTasks.update { if (done) it + t.id else it - t.id }
        scope.launch {
            try {
                services.repository.api().updateTask(t.id, TaskUpdate(done = done))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _doneTasks.update { if (done) it - t.id else it + t.id }
                _taskError.value = (e as? BrainApiException)?.let(describe) ?: (e.message ?: "error")
            }
        }
    }

    fun consumeTaskError() { _taskError.value = null }

    /** Debug design gallery and parity screenshots: show fixed sample data and stop loading from the server. */
    fun preview(ui: TodayUi, extras: TodayExtras) {
        frozen = true; job?.cancel(); extrasJob?.cancel()
        _state.value = ui; _extras.value = extras
    }

    private fun load(fresh: Boolean) {
        if (frozen) return
        job?.cancel()
        val previous = (_state.value as? TodayUi.Loaded)?.takeIf { !fresh }
        _state.value = previous?.copy(refreshing = true, refreshError = null) ?: TodayUi.Loading
        if (fresh) _doneTasks.value = emptySet()
        job = scope.launch {
            _state.value = try {
                TodayUi.Loaded(services.repository.api().today())
            } catch (e: BrainApiException) {
                if (previous != null) previous.copy(refreshing = false, refreshError = describe(e))
                else TodayUi.Failed(e.isAuth, describe(e))
            }
        }
        loadExtras(fresh)
    }

    /** In parallel and in the background: the home appears at once, the cards arrive when they are there. */
    private fun loadExtras(fresh: Boolean) {
        extrasJob?.cancel()
        if (fresh) _extras.value = TodayExtras()
        extrasJob = scope.launch {
            fun <T> one(get: TodayExtras.() -> Extra<T>, set: TodayExtras.(Extra<T>) -> TodayExtras, call: suspend () -> T) = launch {
                _extras.update { it.set(it.get().copy(loading = true)) }
                val r: Extra<T> = try {
                    Extra(call(), loading = false)
                } catch (e: CancellationException) {
                    throw e
                } catch (e: BrainApiException) {
                    Extra(_extras.value.get().value, describe(e), loading = false, hidden = e.status == 404 || e.status == 403)
                } catch (e: Exception) {
                    Extra(_extras.value.get().value, e.message ?: "error", loading = false)
                }
                _extras.update { it.set(r) }
            }
            val api = try { services.sections.api() } catch (e: Exception) { return@launch }
            // saved also for the offline Assist: «che tempo fa?» without a network answers with these
            one({ weather }, { copy(weather = it) }) { api.weather().also { w -> runCatching { onWeather(w) } } }
            one({ finance }, { copy(finance = it) }) { api.finance(historyDays = 31) }
            one({ health }, { copy(health = it) }) { api.health(limit = 7) }
            one({ location }, { copy(location = it) }) { api.currentLocation() }
            one({ notifications }, { copy(notifications = it) }) { api.notifications(limit = 3) }
            // null = the server does not have the card (off, or older): hidden, not an error
            one({ needsYou }, { copy(needsYou = it) }) {
                services.repository.needsYou().get(language()) ?: throw BrainApiException(404, "needs_you.disabled", "not offered")
            }
        }
    }
}
