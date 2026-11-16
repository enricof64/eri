package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.model.CalendarEvent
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

data class AgendaUi(
    val view: AgendaView = AgendaView.DAY,
    /** The selected day (epoch day): Giorno shows it, Settimana and Mese the week and month around it. */
    val day: Long = 0,
    val events: Load<List<CalendarEvent>> = Load.Loading,
    val query: String = "",
    /** Calendars switched off with the filter chips. */
    val hidden: Set<String> = emptySet(),
    val selected: CalendarEvent? = null,
)

/** DEBUG SEAM: the view Agenda opens on (`-eriDevTab agenda-week`); null in normal use. */
var devAgendaView: AgendaView? = null

/** Agenda's state, as Android's `CalendarViewModel`: one fetch per visible range (cached), search, calendar filters. */
class AgendaController(
    private val backend: SectionsBackend,
    private val scope: CoroutineScope,
    /** Today `YYYY-MM-DD` (the phone's zone). */
    private val todayIso: () -> String,
) {
    private val _state = MutableStateFlow(AgendaUi(view = devAgendaView ?: AgendaView.DAY, day = today()))
    val state: StateFlow<AgendaUi> = _state.asStateFlow()
    private val cache = HashMap<Pair<Long, Long>, List<CalendarEvent>>()
    private var job: Job? = null

    fun today(): Long = SectionDates.epochDay(todayIso()) ?: 0L

    fun setView(v: AgendaView) { _state.update { it.copy(view = v) }; load() }
    fun shift(dir: Int) { _state.update { it.copy(day = AgendaMath.shift(it.view, it.day, dir)) }; load() }
    fun goToday() { _state.update { it.copy(day = today()) }; load() }
    /** A day header (Settimana) or a cell (Mese): open that day in Giorno. */
    fun openDay(d: Long) { _state.update { it.copy(day = d, view = AgendaView.DAY) }; load() }
    fun pickDay(d: Long) { _state.update { it.copy(day = d) }; load() }
    fun setQuery(q: String) = _state.update { it.copy(query = q) }
    fun toggleCalendar(c: String) = _state.update { it.copy(hidden = if (c in it.hidden) it.hidden - c else it.hidden + c) }
    fun open(e: CalendarEvent?) = _state.update { it.copy(selected = e) }
    fun reload() { cache.clear(); load() }
    fun start() { if (_state.value.events is Load.Loading) load() }

    private fun load() {
        job?.cancel()
        val s = _state.value
        val key = AgendaMath.range(s.view, s.day)
        cache[key]?.let { c -> _state.update { it.copy(events = Load.Loaded(c)) }; return }
        _state.update { st -> st.copy(events = (st.events as? Load.Loaded)?.copy(refreshing = true, refreshError = null) ?: Load.Loading) }
        job = scope.launch {
            try {
                val list = withUiTimeout { backend.calendar(AgendaMath.iso(key.first), AgendaMath.iso(key.second)) }
                    .sortedWith(compareBy({ it.start.take(10) }, { !it.allDay }, { it.start }))
                cache[key] = list
                _state.update { it.copy(events = Load.Loaded(list)) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val kind = UiError.classify(e)
                _state.update { st ->
                    val cur = st.events
                    st.copy(events = if (cur is Load.Loaded) cur.copy(refreshing = false, refreshError = kind) else Load.Failed(kind))
                }
            }
        }
    }
}
