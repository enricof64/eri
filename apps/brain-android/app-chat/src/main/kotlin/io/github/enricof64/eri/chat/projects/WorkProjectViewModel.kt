package io.github.enricof64.eri.chat.projects

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.history.ForkGraph
import io.github.enricof64.eri.shared.work.ArchitectureView
import io.github.enricof64.eri.shared.work.ProjectHub
import io.github.enricof64.eri.shared.work.Ticket
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class WorkProjectUi(
    val spaceId: String = "",
    val projectId: String = "",
    val tab: WorkTab = WorkTab.CHAT,
    val hub: Loadable<ProjectHub> = Loadable(),
    val tickets: Loadable<List<Ticket>>? = null,
    val graph: Loadable<ForkGraph>? = null,
    val architecture: Loadable<ArchitectureView>? = null,
    val architectureHtml: Loadable<String>? = null,
    val merging: Set<String> = emptySet(),
    val savingColor: Boolean = false,
)

sealed interface WorkProjectEvent {
    data class MergeRequested(val sessionId: String) : WorkProjectEvent
    data class Failed(val message: String) : WorkProjectEvent
    data class ColorChanged(val color: String?) : WorkProjectEvent
}

/**
 * Project work tab (CODE, TICKETS, ARCHITECTURE, FOLDERS).
 * Loads the hub on open; loads tab data on first selection.
 */
class WorkProjectViewModel(
    private val source: WorkProjectSource,
    private val describe: (Throwable) -> String,
) : ViewModel() {

    private val _state = MutableStateFlow(WorkProjectUi())
    val state: StateFlow<WorkProjectUi> = _state.asStateFlow()

    private val _events = MutableSharedFlow<WorkProjectEvent>(extraBufferCapacity = 4)
    val events: SharedFlow<WorkProjectEvent> = _events.asSharedFlow()

    private var hubJob: Job? = null
    private var tabJob: Job? = null
    private var htmlJob: Job? = null
    private var dark = false
    private var lang = "it"

    private fun fail(e: Exception) = _events.tryEmit(WorkProjectEvent.Failed(describe(e)))

    /** Open a project (resets state when spaceId/projectId change; same project = no reload), loads the hub. */
    fun open(spaceId: String, projectId: String) {
        val current = _state.value
        if (current.spaceId == spaceId && current.projectId == projectId) return

        // Cancel stale jobs
        hubJob?.cancel()
        tabJob?.cancel()
        htmlJob?.cancel()

        // Reset state for the new project
        _state.update { WorkProjectUi(spaceId = spaceId, projectId = projectId) }

        // Load hub
        hubJob = viewModelScope.launch {
            try {
                val h = source.hub(spaceId, projectId)
                _state.update { s ->
                    if (s.spaceId == spaceId && s.projectId == projectId) {
                        s.copy(hub = Loadable(loading = false, value = h))
                    } else {
                        s
                    }
                }
                afterHub()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { s ->
                    if (s.spaceId == spaceId && s.projectId == projectId) {
                        s.copy(hub = Loadable(loading = false, error = describe(e)))
                    } else {
                        s
                    }
                }
            }
        }
    }

    /** Select a tab; loads its data on first selection. */
    fun select(tab: WorkTab) {
        _state.update { it.copy(tab = tab) }

        val s = _state.value
        when (tab) {
            WorkTab.CHAT, WorkTab.FOLDERS, WorkTab.SETTINGS -> {
                // No additional data loading needed
            }
            WorkTab.CODE -> {
                // Load forksGraph only if hub is loaded and eriCode is enabled
                if (s.graph != null) return // already loading or loaded
                val hub = s.hub.value ?: return          // asked again once the hub is in (afterHub)
                if (hub.sections.code?.eriCode == true) {
                    loadForksGraph()
                } else {
                    // no ERI Code permission here: no fork graph
                    _state.update { it.copy(graph = Loadable(loading = false, value = null, error = null)) }
                }
            }
            WorkTab.TICKETS -> {
                if (s.tickets != null) return // already loading or loaded
                loadTickets()
            }
            WorkTab.ARCHITECTURE -> {
                if (s.architecture != null) return // already loading or loaded
                loadArchitecture()
            }
        }
    }

    /** The viewer's theme and language; a diagram already shown is rendered again in the new look. */
    fun setLook(dark: Boolean, lang: String) {
        if (dark == this.dark && lang == this.lang) return
        this.dark = dark
        this.lang = lang
        if (_state.value.architecture?.value?.available == true) loadArchitectureHtml()
    }

    /** A tab selected before the hub arrived loads now. */
    private fun afterHub() {
        if (_state.value.tab == WorkTab.CODE) select(WorkTab.CODE)
    }

    fun refresh() {
        val s = _state.value
        hubJob?.cancel()
        tabJob?.cancel()
        htmlJob?.cancel()

        // Reload hub
        _state.update { it.copy(hub = Loadable()) }
        hubJob = viewModelScope.launch {
            try {
                val h = source.hub(s.spaceId, s.projectId)
                _state.update { cur ->
                    if (cur.spaceId == s.spaceId && cur.projectId == s.projectId) {
                        cur.copy(hub = Loadable(loading = false, value = h))
                    } else {
                        cur
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { cur ->
                    if (cur.spaceId == s.spaceId && cur.projectId == s.projectId) {
                        cur.copy(hub = Loadable(loading = false, error = describe(e)))
                    } else {
                        cur
                    }
                }
            }
        }

        // Reload current tab
        when (s.tab) {
            WorkTab.CODE -> {
                _state.update { it.copy(graph = Loadable()) }
                loadForksGraph()
            }
            WorkTab.TICKETS -> {
                _state.update { it.copy(tickets = Loadable()) }
                loadTickets()
            }
            WorkTab.ARCHITECTURE -> {
                _state.update { it.copy(architecture = Loadable(), architectureHtml = null) }
                loadArchitecture()
            }
            else -> {}
        }
    }

    /** «Mergia»: source.merge; while in flight the session id is in `merging`. */
    fun merge(sessionId: String) {
        _state.update { it.copy(merging = it.merging + sessionId) }
        viewModelScope.launch {
            try {
                source.merge(_state.value.spaceId, sessionId)
                _state.update { it.copy(merging = it.merging - sessionId) }
                _events.tryEmit(WorkProjectEvent.MergeRequested(sessionId))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(merging = it.merging - sessionId) }
                fail(e)
            }
        }
    }

    /** Set the project color: updates the hub with the returned colour and emits ColorChanged on success. */
    fun setColor(color: String?) {
        _state.update { it.copy(savingColor = true) }
        viewModelScope.launch {
            try {
                val s = _state.value
                val result = source.setColor(s.spaceId, s.projectId, color)
                _state.update { st ->
                    if (st.spaceId == s.spaceId && st.projectId == s.projectId) {
                        st.copy(
                            hub = st.hub.copy(value = st.hub.value?.copy(project = result)),
                            savingColor = false
                        )
                    } else {
                        st
                    }
                }
                _events.tryEmit(WorkProjectEvent.ColorChanged(color))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(savingColor = false) }
                fail(e)
            }
        }
    }

    private fun loadForksGraph() {
        val s = _state.value
        tabJob?.cancel()
        tabJob = viewModelScope.launch {
            try {
                val g = source.forksGraph(s.spaceId, s.projectId)
                _state.update { cur ->
                    if (cur.spaceId == s.spaceId && cur.projectId == s.projectId) {
                        cur.copy(graph = Loadable(loading = false, value = g))
                    } else {
                        cur
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { cur ->
                    if (cur.spaceId == s.spaceId && cur.projectId == s.projectId) {
                        cur.copy(graph = Loadable(loading = false, error = describe(e)))
                    } else {
                        cur
                    }
                }
            }
        }
    }

    private fun loadTickets() {
        val s = _state.value
        tabJob?.cancel()
        tabJob = viewModelScope.launch {
            try {
                val tickets = source.tickets(s.spaceId, s.projectId)
                _state.update { cur ->
                    if (cur.spaceId == s.spaceId && cur.projectId == s.projectId) {
                        cur.copy(tickets = Loadable(loading = false, value = tickets))
                    } else {
                        cur
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { cur ->
                    if (cur.spaceId == s.spaceId && cur.projectId == s.projectId) {
                        cur.copy(tickets = Loadable(loading = false, error = describe(e)))
                    } else {
                        cur
                    }
                }
            }
        }
    }

    private fun loadArchitecture() {
        val s = _state.value
        tabJob?.cancel()
        tabJob = viewModelScope.launch {
            try {
                val arch = source.architecture(s.spaceId, s.projectId)
                _state.update { cur ->
                    if (cur.spaceId == s.spaceId && cur.projectId == s.projectId) {
                        cur.copy(architecture = Loadable(loading = false, value = arch))
                    } else {
                        cur
                    }
                }
                // Load HTML if available
                if (arch.available) loadArchitectureHtml()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { cur ->
                    if (cur.spaceId == s.spaceId && cur.projectId == s.projectId) {
                        cur.copy(architecture = Loadable(loading = false, error = describe(e)))
                    } else {
                        cur
                    }
                }
            }
        }
    }

    private fun loadArchitectureHtml() {
        val s = _state.value
        htmlJob?.cancel()
        _state.update { it.copy(architectureHtml = Loadable()) }
        htmlJob = viewModelScope.launch {
            try {
                val html = source.architectureHtml(s.spaceId, s.projectId, dark, lang)
                _state.update { cur ->
                    if (cur.spaceId == s.spaceId && cur.projectId == s.projectId) {
                        cur.copy(architectureHtml = Loadable(loading = false, value = html))
                    } else {
                        cur
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { cur ->
                    if (cur.spaceId == s.spaceId && cur.projectId == s.projectId) {
                        cur.copy(architectureHtml = Loadable(loading = false, error = describe(e)))
                    } else {
                        cur
                    }
                }
            }
        }
    }
}
