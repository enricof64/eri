package io.github.enricof64.eri.today

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.model.TaskUpdate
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
}

/** The real backend: the active profile of [repository]. No `device_id` is sent (no «today changed» push exists on iOS). */
class RepositoryTodayBackend(private val repository: BrainRepository) : TodayBackend {
    override suspend fun day(): AgendaWidgetDay = withUiTimeout { repository.agenda().widget() }
    override suspend fun setTaskDone(id: String, done: Boolean) {
        withUiTimeout { repository.api().updateTask(id, TaskUpdate(done = done)) }
    }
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
