// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.model.FileDoc
import io.github.enricof64.eri.shared.model.MemoryAdd
import io.github.enricof64.eri.shared.model.MemoryFacets
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryProvenanceUi
import io.github.enricof64.eri.shared.model.MemoryQuery
import io.github.enricof64.eri.today.ErrorKind
import io.github.enricof64.eri.today.UiError
import io.github.enricof64.eri.today.withUiTimeout
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What a change of Memorie ended in; the screen turns it into one short sentence (a toast). */
sealed interface MemoryNotice {
    enum class Done { SAVED, UPDATED, CONFIRMED, FROM_DOCUMENT, DELETED }
    data class Ok(val what: Done) : MemoryNotice
    /** [kind] says why (offline, timeout, auth, server): the sentence is the same one every screen uses. */
    data class Failed(val kind: ErrorKind) : MemoryNotice
}

/** The kind of the badge under a memory: the rules of [MemoryProvenanceUi.badge] without its Italian words. */
enum class MemoryBadge { CONFLICT, CONFIRMED, TO_CONFIRM }

object MemoryRules {
    fun badge(m: MemoryItem): MemoryBadge? {
        val p = m.provenance ?: return null
        return when {
            p.conflicts.isNotEmpty() -> MemoryBadge.CONFLICT
            p.confirmedAt != null -> MemoryBadge.CONFIRMED
            p.kind == "conversation" && p.saidBy != "person" -> MemoryBadge.TO_CONFIRM
            else -> null
        }
    }

    /** «Confirm» is offered until the person confirmed it (or fixed it: their own text is confirmed by definition). */
    fun canConfirm(m: MemoryItem): Boolean = !MemoryProvenanceUi.isConfirmed(m)

    /** The text can be saved: not blank, and not the same as now. */
    fun canSave(m: MemoryItem, draft: String): Boolean = draft.isNotBlank() && draft.trim() != m.memory.trim()
}

/** What Memorie shows: the search, the list, the chips behind it, the review queue, the open memory and the open document. */
data class MemoriesUi(
    val query: MemoryQuery = MemoryQuery(),
    val list: Load<List<MemoryItem>> = Load.Loading,
    val facets: MemoryFacets = MemoryFacets(),
    val selected: MemoryItem? = null,
    /** SPEC §166 «Da rivedere»: conflicts + chat facts nobody confirmed (null = not loaded). */
    val review: List<MemoryItem>? = null,
    /** The list shows the review instead of the memories. */
    val showReview: Boolean = false,
    /** The source document opened from a memory's chip. */
    val doc: Load<FileDoc>? = null,
    val docPage: Int? = null,
    /** A change is running: its buttons wait. */
    val busy: Boolean = false,
    val notice: MemoryNotice? = null,
)

/** Ids of the agents' scopes, hidden from the people chips: their memories are infrastructure. */
private val AGENT_SCOPES = setOf("assistant", "jarvis")

/**
 * Search, open, fix, confirm, delete and add memories, the review queue and the source document (SPEC §166, §407, 552): the
 * logic of Android's old `MemoriesViewModel`, with the screen's state in one place. [backend] is the server of one profile
 * (and, in the Work shell, one space); [scope] is the screen's (a view model's, the shell's).
 */
class MemoriesController(
    private val backend: MemoriesBackend,
    private val scope: CoroutineScope,
) {
    private val _state = MutableStateFlow(MemoriesUi())
    val state: StateFlow<MemoriesUi> = _state.asStateFlow()
    private var job: Job? = null
    private var started = false

    /** The people of the scope, without the agents (none in a work space: it has one scope). */
    val scopeUsers: List<String> get() = backend.scopeUsers.filter { it !in AGENT_SCOPES }

    /** The first load of list, chips and review queue; once (a screen that comes back finds what it left). */
    fun start() {
        if (started) return
        started = true
        reload(); loadFacets(); loadReview()
    }

    /** Another profile: the data is another person's. */
    fun reset() {
        job?.cancel()
        started = true
        _state.value = MemoriesUi()
        reload(); loadFacets(); loadReview()
    }

    /** SPEC §166: the «Da rivedere» list, the same API as the web «Memorie» tab; quiet on failure (the chip is simply not shown). */
    fun loadReview() {
        scope.launch {
            try {
                val r = withUiTimeout { backend.review(_state.value.query.userId) }
                _state.update { it.copy(review = r) }
                if (_state.value.showReview) reload()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
            }
        }
    }

    fun toggleReview() {
        _state.update { it.copy(showReview = !it.showReview) }
        reload()
    }

    private fun loadFacets() {
        scope.launch {
            try {
                val f = withUiTimeout { backend.facets(_state.value.query.userId) }
                _state.update { it.copy(facets = f) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
            }
        }
    }

    /** A new search; with a delay it waits for the last key (not one call per letter). */
    fun setQuery(q: MemoryQuery, debounceMs: Long = 0) {
        val userChanged = q.userId != _state.value.query.userId
        _state.update { it.copy(query = q) }
        reload(debounceMs)
        if (userChanged) { loadFacets(); loadReview() }
    }

    fun reload(debounceMs: Long = 0) {
        job?.cancel()
        val prev = _state.value.list as? Load.Loaded
        _state.update { it.copy(list = prev?.copy(refreshing = true, refreshError = null) ?: Load.Loading) }
        job = scope.launch {
            if (debounceMs > 0) delay(debounceMs)
            val q = _state.value.query
            val res: Load<List<MemoryItem>> = try {
                when {
                    _state.value.showReview -> _state.value.review?.let { Load.Loaded(it) } ?: Load.Loading
                    // «Cosa so di te su X» (SPEC §166): provenance + check against the documents
                    q.text.isNotBlank() && q.category == null && q.tag == null ->
                        Load.Loaded(withUiTimeout { backend.about(q.text, q.userId, q.limit.coerceAtMost(50)) })
                    else -> Load.Loaded(withUiTimeout { backend.memories(q) })
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Load.Failed(UiError.classify(e))
            }
            _state.update { it.copy(list = res) }
        }
    }

    /** Debug design gallery and parity shots: fixed sample memories, no server. */
    fun preview(items: List<MemoryItem>, facets: MemoryFacets) {
        job?.cancel()
        _state.update { it.copy(list = Load.Loaded(items), facets = facets) }
    }

    fun select(m: MemoryItem?) = _state.update { it.copy(selected = m) }
    fun noticeShown() = _state.update { it.copy(notice = null) }

    fun add(text: String, category: String? = null, userId: String? = null) = run(MemoryNotice.Done.SAVED) {
        backend.add(MemoryAdd(text = text.trim(), userId = userId, category = category?.ifBlank { null }))
        reload()
    }

    /** «Correggi»: the person's own text, so it becomes stated and confirmed (SPEC §166). */
    fun update(m: MemoryItem, text: String) = run(MemoryNotice.Done.UPDATED) {
        backend.update(m.id, text.trim())
        replace(fresh(m) { m.copy(memory = text.trim()) })
    }

    fun confirm(m: MemoryItem) = run(MemoryNotice.Done.CONFIRMED) {
        backend.confirm(m.id)
        replace(fresh(m) { MemoryProvenanceUi.confirmed(m, "now") })
    }

    fun useDocument(m: MemoryItem) = run(MemoryNotice.Done.FROM_DOCUMENT) {
        backend.useDocument(m.id, m.provenance?.conflicts?.firstOrNull()?.docId)
        replace(fresh(m) { m })
    }

    fun delete(m: MemoryItem) = run(MemoryNotice.Done.DELETED) {
        backend.delete(m.id)
        _state.update { s ->
            val list = (s.list as? Load.Loaded)?.let { ok -> ok.copy(value = ok.value.filterNot { it.id == m.id }) } ?: s.list
            s.copy(selected = null, list = list, review = s.review?.filterNot { it.id == m.id })
        }
    }

    /** The chip: the source document's text (the page is shown as a hint). */
    fun openDocument(m: MemoryItem) {
        val id = MemoryProvenanceUi.documentId(m) ?: return
        _state.update { it.copy(doc = Load.Loading, docPage = m.provenance?.page) }
        scope.launch {
            val res: Load<FileDoc> = try {
                Load.Loaded(withUiTimeout { backend.file(id, m.userId, m.provenance?.source) })
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Load.Failed(UiError.classify(e))
            }
            _state.update { if (it.doc == null) it else it.copy(doc = res) }
        }
    }

    fun closeDocument() = _state.update { it.copy(doc = null, docPage = null) }

    /** The server's copy of the memory, or [fallback] when it cannot be read back (the change itself went through). */
    private suspend fun fresh(m: MemoryItem, fallback: () -> MemoryItem): MemoryItem =
        try { withUiTimeout { backend.memory(m.id) } } catch (e: CancellationException) { throw e } catch (_: Exception) { fallback() }

    private fun replace(m: MemoryItem) = _state.update { s ->
        val list = (s.list as? Load.Loaded)?.let { ok -> ok.copy(value = ok.value.map { if (it.id == m.id) m else it }) } ?: s.list
        s.copy(
            selected = if (s.selected?.id == m.id) m else s.selected,
            list = list,
            // a reviewed memory leaves the queue unless it still needs a look
            review = s.review?.mapNotNull { if (it.id != m.id) it else m.takeIf { x -> x.provenance?.needsReview == true || x.provenance?.conflicts?.isNotEmpty() == true } },
        )
    }

    private fun run(done: MemoryNotice.Done, block: suspend () -> Unit) {
        if (_state.value.busy) return
        _state.update { it.copy(busy = true) }
        scope.launch {
            val notice = try {
                withUiTimeout { block() }
                MemoryNotice.Ok(done)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                MemoryNotice.Failed(UiError.classify(e))
            }
            _state.update { it.copy(busy = false, notice = notice) }
        }
    }
}
