package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryProvenanceUi
import io.github.enricof64.eri.today.ErrorKind
import io.github.enricof64.eri.today.UiError
import io.github.enricof64.eri.today.withUiTimeout
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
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

/** What Memorie shows besides the list: the review queue, the open memory. */
data class MemoriesUi(
    /** The memories that need a look (conflicts first); null = not loaded yet. */
    val review: List<MemoryItem>? = null,
    /** The list is the review queue instead of the search. */
    val showReview: Boolean = false,
    val selected: MemoryItem? = null,
    /** A call is running: the buttons wait. */
    val busy: Boolean = false,
    val notice: MemoryNotice? = null,
)

/**
 * Open, fix, confirm, delete and add memories, and the review queue (SPEC §166, §407), as Android's `MemoriesViewModel`.
 * [list] is the loader of the plain list: a change is shown there at once (no reload) and the server has the final word on the next pull.
 */
class MemoriesController(
    private val backend: SectionsBackend,
    private val scope: CoroutineScope,
    private val list: Loader<List<MemoryItem>>,
) {
    private val _state = MutableStateFlow(MemoriesUi())
    val state: StateFlow<MemoriesUi> = _state.asStateFlow()

    /** The count behind the «N to review» chip; quiet on failure (the chip is simply not shown). */
    fun loadReview() {
        scope.launch {
            try {
                val r = withUiTimeout { backend.memoryReview() }
                _state.update { it.copy(review = r) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
            }
        }
    }

    fun toggleReview() { _state.update { it.copy(showReview = !it.showReview) }; if (_state.value.showReview) loadReview() }
    fun select(m: MemoryItem?) = _state.update { it.copy(selected = m) }
    fun noticeShown() = _state.update { it.copy(notice = null) }

    fun add(text: String) = run(MemoryNotice.Done.SAVED) {
        backend.addMemory(text)
        list.refresh()
    }

    /** «Correggi»: the person's own text. */
    fun update(m: MemoryItem, text: String) = run(MemoryNotice.Done.UPDATED) {
        backend.updateMemory(m.id, text)
        replace(fresh(m) { m.copy(memory = text.trim()) })
    }

    fun confirm(m: MemoryItem) = run(MemoryNotice.Done.CONFIRMED) {
        backend.confirmMemory(m.id)
        replace(fresh(m) { MemoryProvenanceUi.confirmed(m, "now") })
    }

    fun useDocument(m: MemoryItem) = run(MemoryNotice.Done.FROM_DOCUMENT) {
        backend.useDocument(m.id, m.provenance?.conflicts?.firstOrNull()?.docId)
        replace(fresh(m) { m })
    }

    fun delete(m: MemoryItem) = run(MemoryNotice.Done.DELETED) {
        backend.deleteMemory(m.id)
        list.update { l -> l.filterNot { it.id == m.id } }
        _state.update { s -> s.copy(selected = null, review = s.review?.filterNot { it.id == m.id }) }
    }

    /** The server's copy of the memory, or [fallback] when it cannot be read back (the change itself went through). */
    private suspend fun fresh(m: MemoryItem, fallback: () -> MemoryItem): MemoryItem =
        try { withUiTimeout { backend.memory(m.id) } } catch (e: CancellationException) { throw e } catch (_: Exception) { fallback() }

    private fun replace(m: MemoryItem) {
        list.update { l -> l.map { if (it.id == m.id) m else it } }
        _state.update { s ->
            s.copy(
                selected = if (s.selected?.id == m.id) m else s.selected,
                // a reviewed memory leaves the queue unless it still needs a look
                review = s.review?.mapNotNull { if (it.id != m.id) it else m.takeIf { x -> x.provenance?.needsReview == true || x.provenance?.conflicts?.isNotEmpty() == true } },
            )
        }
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
