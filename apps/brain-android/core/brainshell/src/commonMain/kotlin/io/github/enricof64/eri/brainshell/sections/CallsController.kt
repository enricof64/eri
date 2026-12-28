// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.model.CallRecord
import io.github.enricof64.eri.shared.model.TaskCreate
import io.github.enricof64.eri.today.ErrorKind
import io.github.enricof64.eri.today.UiError
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What a change to a call ended in; the screen turns it into one short sentence (a toast). */
sealed interface CallNotice {
    data object Undone : CallNotice
    data object Deleted : CallNotice
    data object TaskCreated : CallNotice
    /** What the host's import of the recordings says it did (its own words, as it keeps them). */
    data class Scan(val text: String) : CallNotice
    data class Failed(val kind: ErrorKind) : CallNotice
}

data class CallsUi(
    val list: Load<List<CallRecord>> = Load.Loading,
    val selected: CallRecord? = null,
    val detail: Load<CallRecord>? = null,
    val busy: Boolean = false,
    val scanning: Boolean = false,
    val createdTasks: Set<String> = emptySet(),
    val notice: CallNotice? = null,
    /** The opened id does not exist (a stale `brain://calls/<id>` link): a not-found state, not an empty call. */
    val missing: Boolean = false,
)

/**
 * Chiamate: the summaries of the calls, one open at a time, and what can be done to it (Android's screen, SPEC 604). [scan] = the host's
 * import of the recordings (Android reads them from a folder; null = this platform has none), returns what it says about the run.
 */
class CallsController(
    private val backend: CallsBackend,
    private val scope: CoroutineScope,
    private val scan: (suspend () -> String?)? = null,
) {
    private val _state = MutableStateFlow(CallsUi())
    val state: StateFlow<CallsUi> = _state.asStateFlow()
    private var job: Job? = null
    private var detailJob: Job? = null
    private var poll: Job? = null
    private var started = false

    val canChange: Boolean get() = backend.canChange
    val canScan: Boolean get() = scan != null

    /** The first load, once. */
    fun start() {
        if (started) return
        started = true
        reload()
    }

    /** Another profile: the data is another person's. */
    fun reset() {
        job?.cancel(); detailJob?.cancel(); poll?.cancel()
        started = true
        _state.value = CallsUi()
        reload()
    }

    fun reload() {
        job?.cancel()
        val prev = _state.value.list as? Load.Loaded
        _state.update { it.copy(list = prev?.copy(refreshing = true) ?: Load.Loading) }
        job = scope.launch {
            val r = loadResult { backend.calls(100) }
            _state.update { it.copy(list = r) }
            // Calls still being worked on (transcript, summary): look again
            poll?.cancel()
            if ((r as? Load.Loaded)?.value?.any { it.inProgress } == true) poll = scope.launch { delay(POLL_MS); reload() }
        }
    }

    fun open(id: String?, preview: CallRecord? = null) {
        detailJob?.cancel()
        if (id == null) { _state.update { it.copy(selected = null, detail = null, missing = false) }; return }
        val sel = preview ?: (_state.value.list as? Load.Loaded)?.value?.firstOrNull { it.id == id } ?: CallRecord(id = id)
        _state.update { it.copy(selected = sel, detail = Load.Loading, missing = false) }
        detailJob = scope.launch {
            var gone = false
            val r = loadResult { try { backend.call(id) } catch (e: BrainApiException) { gone = e.status == 404; throw e } }
            _state.update { it.copy(detail = r, selected = (r as? Load.Loaded)?.value ?: it.selected, missing = gone) }
        }
    }

    fun undo(c: CallRecord) {
        _state.update { it.copy(busy = true) }
        scope.launch {
            try {
                val r = backend.undo(c.id)
                _state.update { it.copy(busy = false, selected = r, detail = Load.Loaded(r), notice = CallNotice.Undone) }
                reload()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(busy = false, notice = CallNotice.Failed(UiError.classify(e))) }
            }
        }
    }

    fun delete(c: CallRecord) {
        _state.update { it.copy(busy = true) }
        scope.launch {
            try {
                backend.delete(c.id)
                _state.update { it.copy(busy = false, selected = null, detail = null, notice = CallNotice.Deleted) }
                reload()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(busy = false, notice = CallNotice.Failed(UiError.classify(e))) }
            }
        }
    }

    fun createTask(c: CallRecord, title: String, due: String?) {
        scope.launch {
            try {
                // what the server keeps next to the task: where it came from (in the language of the server's data, as Android always sent it)
                val desc = "Dalla chiamata con ${c.label}" + (c.startedAt?.let { " del " + it.take(10) } ?: "")
                backend.addTask(TaskCreate(title = title, dueDate = due?.takeIf { it.length >= 10 }?.let { "${it.take(10)}T09:00:00Z" }, description = desc))
                _state.update { it.copy(createdTasks = it.createdTasks + (c.id + "/" + title), notice = CallNotice.TaskCreated) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(notice = CallNotice.Failed(UiError.classify(e))) }
            }
        }
    }

    /** «Scan now»: the host's import runs, then the list is read again. */
    fun scanNow() {
        val run = scan ?: return
        _state.update { it.copy(scanning = true) }
        scope.launch {
            val said = try { run() } catch (e: CancellationException) { throw e } catch (_: Exception) { null }
            val note = said?.takeIf { t -> t.isNotBlank() }?.let { t -> CallNotice.Scan(t) }
            _state.update { it.copy(scanning = false, notice = note) }
            reload()
        }
    }

    fun noticeShown() = _state.update { it.copy(notice = null) }

    /** Debug design gallery and the parity shots: fixed sample data, no server. */
    fun preview(list: List<CallRecord>, selected: CallRecord? = null, createdTasks: Set<String> = emptySet()) {
        job?.cancel(); detailJob?.cancel(); poll?.cancel()
        _state.update { it.copy(list = Load.Loaded(list), selected = selected, detail = selected?.let { c -> Load.Loaded(c) }, createdTasks = createdTasks) }
    }

    private companion object { const val POLL_MS = 10_000L }
}
