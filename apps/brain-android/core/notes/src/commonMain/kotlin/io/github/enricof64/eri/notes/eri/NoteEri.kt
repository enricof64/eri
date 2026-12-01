// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.eri

import io.github.enricof64.eri.notes.ui.Checklists
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.MemoryCreate
import io.github.enricof64.eri.shared.model.TaskCreate
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.notes.NoteEriAnswer
import io.github.enricof64.eri.shared.notes.NoteEriRequest
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What «Chiedi a ERI» needs from the server (SPEC §24.5 and the existing per-user APIs). */
interface EriBackend {
    /** `POST /v1/notes/eri`: brief, summary or tasks. */
    suspend fun ask(action: String, title: String, content: String): NoteEriAnswer
    /** `POST /v1/app/tasks`: into the user's own task store. */
    suspend fun addTask(title: String, description: String)
    /** `POST /v1/app/memories`: the user's Second Brain memory. */
    suspend fun remember(text: String)
}

/** The active profile's server; [lang] = the phone's language (ERI answers in it). */
class RepositoryEriBackend(private val repository: BrainRepository, private val lang: () -> String) : EriBackend {
    override suspend fun ask(action: String, title: String, content: String): NoteEriAnswer =
        repository.notes().eri(NoteEriRequest(action, title, content, lang()))

    override suspend fun addTask(title: String, description: String) {
        repository.api().addTask(TaskCreate(title = title, description = description))
    }

    override suspend fun remember(text: String) {
        repository.api().addMemory(MemoryCreate(text = text, tags = listOf("eri-note")))
    }
}

/** The «Chiedi a ERI» popup above the editor's format pill. */
data class EriState(
    val open: Boolean = false,
    /** A request is running: the orb thinks. */
    val busy: Boolean = false,
    val step: Step = Step.BRIEF,
    /** ERI's two sentences about the note (first answer, also what «Salva in memoria» saves). */
    val brief: String? = null,
    val summary: String? = null,
    /** «Crea task»: proposals (the note's open checklist items, or ERI's) and the ones still picked. */
    val tasks: List<String> = emptyList(),
    val picked: Set<Int> = emptySet(),
    /** The tasks came from the note's own checklist (no model call). */
    val tasksFromChecklist: Boolean = false,
    val done: Done? = null,
    val failure: Failure? = null,
    /** Bumped when an answer arrives: the orb speaks for a moment. */
    val answers: Int = 0,
) {
    enum class Step { BRIEF, SUMMARY, TASKS }

    sealed interface Done {
        data class TasksCreated(val count: Int) : Done
        data object Remembered : Done
        data object SummaryAdded : Done
        data object NoTasks : Done
    }

    data class Failure(val offline: Boolean, val message: String)
}

/**
 * «Chiedi a ERI» on the open note: ERI reads it and answers in two sentences,
 * then «Riassumi», «Crea task» (proposals the user confirms) and «Salva in
 * memoria». Every request is the user's tap; nothing runs by itself.
 */
class NoteEri(
    private val scope: CoroutineScope,
    private val backend: EriBackend,
    /** The note as it is on screen now: (title, Markdown). */
    private val note: () -> Pair<String, String>,
    /** «Dalla nota «%1$s»» for the task's description. */
    private val taskDescription: (String) -> String,
    /** «Nota «%1$s»: %2$s» for the memory. */
    private val memoryText: (String, String) -> String,
) {
    private val _state = MutableStateFlow(EriState())
    val state: StateFlow<EriState> = _state.asStateFlow()
    private var job: Job? = null

    private fun run(block: suspend () -> Unit) {
        job?.cancel()
        _state.update { it.copy(busy = true, failure = null, done = null) }
        job = scope.launch {
            try {
                block()
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                _state.update { it.copy(busy = false, failure = EriState.Failure(e.isNetwork, e.message ?: e.code)) }
            } catch (e: Exception) {
                _state.update { it.copy(busy = false, failure = EriState.Failure(false, e.message ?: e::class.simpleName.orEmpty())) }
            }
        }
    }

    /** The orb: open the popup and read the note (again, if it was open). */
    fun open() {
        _state.value = EriState(open = true)
        brief()
    }

    /** The popup without asking anything (ERI may not read notes: it only offers ERI Chat). */
    fun show() {
        job?.cancel()
        _state.value = EriState(open = true)
    }

    private fun brief() = run {
        val (t, c) = note()
        val a = backend.ask("brief", t, c)
        _state.update { it.copy(busy = false, brief = a.text.trim(), step = EriState.Step.BRIEF, answers = it.answers + 1) }
    }

    fun retry() = when (_state.value.step) {
        EriState.Step.BRIEF -> brief()
        EriState.Step.SUMMARY -> summarize()
        EriState.Step.TASKS -> proposeTasks()
    }

    fun summarize() = run {
        _state.update { it.copy(step = EriState.Step.SUMMARY) }
        val (t, c) = note()
        val a = backend.ask("summary", t, c)
        _state.update { it.copy(busy = false, summary = a.text.trim(), answers = it.answers + 1) }
    }

    /** The note's open checklist items when it has some, otherwise ERI's proposals. */
    fun proposeTasks() = run {
        _state.update { it.copy(step = EriState.Step.TASKS, tasks = emptyList(), picked = emptySet()) }
        val (t, c) = note()
        val own = openItems(c)
        val list = own.ifEmpty { backend.ask("tasks", t, c).tasks.map { it.trim() }.filter { it.isNotEmpty() } }
        _state.update {
            it.copy(busy = false, tasks = list, picked = list.indices.toSet(), tasksFromChecklist = own.isNotEmpty(),
                done = if (list.isEmpty()) EriState.Done.NoTasks else null, answers = it.answers + 1)
        }
    }

    fun toggleTask(i: Int) = _state.update { s -> s.copy(picked = if (i in s.picked) s.picked - i else s.picked + i) }

    fun createTasks() {
        val s = _state.value
        val chosen = s.tasks.filterIndexed { i, _ -> i in s.picked }
        if (chosen.isEmpty()) return
        run {
            val (t, _) = note()
            var made = 0
            try {
                for (title in chosen) {
                    backend.addTask(title, taskDescription(t))
                    made++
                }
            } finally {
                // the ones already made stay made: never offer them again
                if (made > 0) _state.update { st -> st.copy(tasks = st.tasks.filterNot { it in chosen.take(made) }, picked = emptySet()) }
            }
            _state.update { it.copy(busy = false, done = EriState.Done.TasksCreated(made)) }
        }
    }

    /** Saves ERI's two sentences (asked first if not there yet) as a memory. */
    fun remember() = run {
        val (t, c) = note()
        val text = _state.value.brief?.takeIf { it.isNotBlank() }
            ?: backend.ask("brief", t, c).text.trim().also { b -> _state.update { it.copy(brief = b) } }
        backend.remember(memoryText(t, text))
        _state.update { it.copy(busy = false, done = EriState.Done.Remembered) }
    }

    fun summaryAdded() = _state.update { it.copy(done = EriState.Done.SummaryAdded) }

    fun close() {
        job?.cancel()
        _state.value = EriState()
    }

    companion object {
        /** `- [ ] x` items not done yet, as task titles. */
        fun openItems(content: String): List<String> =
            Checklists.segments(content).filterIsInstance<Checklists.Segment.Check>()
                .filter { !it.checked }.map { it.text.trim() }.filter { it.isNotEmpty() }.distinct().take(20)
    }
}
