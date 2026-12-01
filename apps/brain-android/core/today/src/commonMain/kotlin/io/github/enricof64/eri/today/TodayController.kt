// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.today

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.TaskUpdate
import io.github.enricof64.eri.shared.model.Weather
import io.github.enricof64.eri.shared.needsyou.NeedsYou
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What the screen needs from the server: the day, and the tick of a task. An interface so the controller is tested with a fake. */
interface TodayBackend {
    suspend fun day(): AgendaWidgetDay
    suspend fun setTaskDone(id: String, done: Boolean)

    // The extra cards of Android's Today. Each is optional: a failure just leaves its card out. The defaults are for fakes.
    suspend fun weather(): Weather? = null
    suspend fun notifications(): InboxPage? = null
    suspend fun journal(): JournalEntry? = null
    suspend fun finance(): Finance? = null
    suspend fun health(): Health? = null
    /** «Needs you» (brain-assist SPEC §421): the person's one card; null = the server does not offer it (off, or older). */
    suspend fun needsYou(): NeedsYou? = null
}

/** What the cards under the day show; a null/false member = that card is not shown (not loaded yet, failed, or the person has none). */
data class TodayExtras(
    val weather: Weather? = null,
    val notifications: InboxPage? = null,
    /** The journal answered (so the card can say «no page yet»), with [journal] = the newest entry or null. */
    val journalLoaded: Boolean = false,
    val journal: JournalEntry? = null,
    val finance: Finance? = null,
    val health: Health? = null,
    /** The «Needs you» card; null = not offered, not loaded yet or empty (see [NeedsYouRules.shown]). */
    val needsYou: NeedsYou? = null,
)

/** The real backend: the active profile of [repository]. No `device_id` is sent (no «today changed» push exists on iOS). */
class RepositoryTodayBackend(
    private val repository: BrainRepository,
    /** The language of the phone (`it`, `en`…) for the titles of the «Needs you» card; null = the server's default. */
    private val lang: () -> String? = { null },
) : TodayBackend {
    override suspend fun day(): AgendaWidgetDay = withUiTimeout { repository.agenda().widget() }
    override suspend fun setTaskDone(id: String, done: Boolean) {
        withUiTimeout { repository.api().updateTask(id, TaskUpdate(done = done)) }
    }
    override suspend fun weather(): Weather = withUiTimeout { repository.sections().weather() }
    override suspend fun notifications(): InboxPage = withUiTimeout { repository.sections().notifications(limit = 3) }
    override suspend fun journal(): JournalEntry? = withUiTimeout { repository.sections().journal(limit = 1) }.firstOrNull()
    override suspend fun finance(): Finance = withUiTimeout { repository.sections().finance(historyDays = 31) }
    override suspend fun health(): Health = withUiTimeout { repository.sections().health(limit = 7) }
    override suspend fun needsYou(): NeedsYou? = withUiTimeout { repository.needsYou().get(lang()) }
}

sealed interface TodayUi {
    data object Loading : TodayUi

    /** [loadedAtSec]: epoch seconds of the answer (the staleness rule); [refreshError]: the last refresh failed, the old day stays. */
    data class Loaded(
        val day: AgendaWidgetDay,
        val loadedAtSec: Long,
        val refreshing: Boolean = false,
        val refreshError: ErrorKind? = null,
    ) : TodayUi

    /** Nothing to show: [kind] says why ([ErrorKind.AUTH] = the token is not accepted: a different message, not a «try again»). */
    data class Failed(val kind: ErrorKind) : TodayUi {
        val auth: Boolean get() = kind == ErrorKind.AUTH
    }
}

/**
 * State of «Oggi». One per active profile (the shell makes a new one when the profile changes).
 * Pull-first (design doc): [refreshIfStale] is called when the app comes to the foreground.
 */
class TodayController(
    private val backend: TodayBackend,
    private val scope: CoroutineScope,
    private val nowSec: () -> Long = { kotlin.time.Clock.System.now().epochSeconds },
) {
    private val _state = MutableStateFlow<TodayUi>(TodayUi.Loading)
    val state: StateFlow<TodayUi> = _state.asStateFlow()

    private val _extras = MutableStateFlow(TodayExtras())
    val extras: StateFlow<TodayExtras> = _extras.asStateFlow()

    private val _done = MutableStateFlow<Set<String>>(emptySet())
    /** Tasks ticked here (the checkbox answers at once, the server after); a successful reload drops them. */
    val done: StateFlow<Set<String>> = _done.asStateFlow()

    private val _taskError = MutableStateFlow<ErrorKind?>(null)
    val taskError: StateFlow<ErrorKind?> = _taskError.asStateFlow()

    private var job: Job? = null

    /** Loads when nothing was loaded yet or the last answer is older than [maxAgeSec]; never while a load runs. */
    fun refreshIfStale(maxAgeSec: Long = STALE_AFTER_S) {
        val s = _state.value
        val stale = when (s) {
            is TodayUi.Loaded -> s.refreshing.not() && nowSec() - s.loadedAtSec >= maxAgeSec
            is TodayUi.Loading -> job?.isActive != true
            is TodayUi.Failed -> true
        }
        if (stale) load()
    }

    /** Pull-to-refresh / «Try again»: always reloads. The old day stays on screen while it does. */
    fun refresh() = load()

    private fun load() {
        job?.cancel()
        val previous = _state.value as? TodayUi.Loaded
        _state.value = previous?.copy(refreshing = true, refreshError = null) ?: TodayUi.Loading
        loadExtras()
        job = scope.launch {
            _state.value = try {
                val day = backend.day()
                _done.value = emptySet()
                TodayUi.Loaded(day, loadedAtSec = nowSec())
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val kind = UiError.classify(e)
                if (previous != null) previous.copy(refreshing = false, refreshError = kind) else TodayUi.Failed(kind)
            }
        }
    }

    private var extrasJob: Job? = null

    /** The cards under the day load beside it, each on its own: one that fails is left out and the others stay. */
    private fun loadExtras() {
        extrasJob?.cancel()
        extrasJob = scope.launch {
            fun <T> one(fetch: suspend () -> T?, set: TodayExtras.(T?, Boolean) -> TodayExtras) {
                launch {
                    val r = try { Result.success(fetch()) } catch (e: CancellationException) { throw e } catch (e: Exception) { Result.failure(e) }
                    _extras.update { it.set(r.getOrNull(), r.isSuccess) }
                }
            }
            one(backend::weather) { v, _ -> copy(weather = v ?: weather) }
            one(backend::notifications) { v, _ -> copy(notifications = v ?: notifications) }
            one(backend::journal) { v, ok -> if (ok) copy(journalLoaded = true, journal = v) else this }
            one(backend::finance) { v, _ -> copy(finance = v ?: finance) }
            one(backend::health) { v, _ -> copy(health = v ?: health) }
            // a server that stopped offering the card (null) clears it; a failed read keeps what was shown
            one(backend::needsYou) { v, ok -> if (ok) copy(needsYou = v) else this }
        }
    }

    /** The round checkbox: ticks (or reopens) a task; reverted if the server refuses. A task without an id is not tickable. */
    fun toggleTask(id: String) {
        if (id.isBlank()) return
        val nowDone = id !in _done.value
        _done.update { if (nowDone) it + id else it - id }
        scope.launch {
            try {
                backend.setTaskDone(id, nowDone)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _done.update { if (nowDone) it - id else it + id }
                _taskError.value = UiError.classify(e)
            }
        }
    }

    fun consumeTaskError() { _taskError.value = null }

    companion object {
        /** The same five minutes as the Android widget's foreground fetch (SPEC §177.3). */
        const val STALE_AFTER_S = 300L
    }
}
