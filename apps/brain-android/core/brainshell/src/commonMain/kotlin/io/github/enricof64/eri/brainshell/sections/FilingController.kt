// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.filing.FilingCard
import io.github.enricof64.eri.shared.filing.FilingCardAnswer
import io.github.enricof64.eri.shared.filing.FilingCards
import io.github.enricof64.eri.shared.filing.FilingFolder
import io.github.enricof64.eri.shared.filing.FilingFolders
import io.github.enricof64.eri.shared.filing.FilingItemRef
import io.github.enricof64.eri.shared.filing.FilingPolicyView
import io.github.enricof64.eri.shared.filing.FilingSessionView
import io.github.enricof64.eri.shared.filing.FilingStep
import io.github.enricof64.eri.shared.filing.FilingStepAnswer
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.FilingApi
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

// «To tidy» (brain-assist SPEC §999.5): the filing assistant's decision cards (one at a time, one question, one tap) and the weekly
// «sistemiamo» session. The server decides and validates everything again; this only asks and says why it failed.

interface FilingBackend {
    suspend fun cards(): FilingCards
    suspend fun answerCard(id: String, action: String, nonce: String, space: String?, folder: String?, anyway: Boolean): FilingCardAnswer
    suspend fun session(): FilingSessionView
    suspend fun startSession(): FilingStep
    suspend fun answerStep(session: String, step: String, action: String, items: List<FilingItemRef>, anyway: Boolean): FilingStepAnswer
    suspend fun policy(space: String): FilingPolicyView
}

class ApiFilingBackend(private val api: suspend () -> FilingApi) : FilingBackend {
    override suspend fun cards() = api().cards()
    override suspend fun answerCard(id: String, action: String, nonce: String, space: String?, folder: String?, anyway: Boolean) =
        api().answerCard(id, action, nonce, space, folder, anyway)
    override suspend fun session() = api().session()
    override suspend fun startSession() = api().startSession()
    override suspend fun answerStep(session: String, step: String, action: String, items: List<FilingItemRef>, anyway: Boolean) =
        api().answerStep(session, step, action, items, anyway)
    override suspend fun policy(space: String) = api().policy(space)
}

/** What the screen says after a tap, as a key: the words live in the string resources (IT and EN), never in the server's text. */
enum class FilingNote { MOVED, DONE, RELOAD, SENSITIVE, FOLDER_GONE, ALREADY, BLOCKED, REFUSED, OFFLINE, ERROR }

/** The sentence for a failed request, from the server's stable code and the status. */
fun filingNote(e: Throwable): FilingNote {
    val x = e as? BrainApiException ?: return FilingNote.ERROR
    return when (x.code) {
        "filing.bad_nonce", "filing.no_such_card" -> FilingNote.RELOAD
        "filing.sensitive_shared" -> FilingNote.SENSITIVE
        "filing.folder_gone" -> FilingNote.FOLDER_GONE
        "filing.not_open", "filing.duplicate" -> FilingNote.ALREADY
        "filing.fetch_blocked", "filing.fetch_gate_needed" -> FilingNote.BLOCKED
        else -> if (x.status == 0) FilingNote.OFFLINE else FilingNote.ERROR
    }
}

/** The sentence after a session answer: how many were done and how many refused, never a list. */
fun filingOutcome(a: FilingStepAnswer): FilingNote? = when {
    a.detail == "sensitive_shared" -> FilingNote.SENSITIVE
    a.detail == "folder_gone" -> FilingNote.FOLDER_GONE
    a.refused > 0 && a.done == 0 -> FilingNote.REFUSED
    a.done > 0 -> FilingNote.DONE
    else -> null
}

/** The buttons of a session step. A step this build does not know can only be skipped: never a yes by mistake. */
fun filingStepActions(step: FilingStep): List<String> = when (step.kind) {
    "card", "group" -> listOf("yes", "skip")
    "backlog" -> listOf("yes", "no", "skip")
    "rule", "audit" -> listOf("yes", "no")
    else -> listOf("skip")
}

data class FilingUi(
    /** null = not asked yet; false = the filer is off here (`filing.off`) or unreachable: the panel draws nothing. */
    val on: Boolean? = null,
    val cards: List<FilingCard> = emptyList(),
    val later: Int = 0,
    val waiting: FilingSessionView = FilingSessionView(),
    val picking: Boolean = false,
    val choices: List<FilingFolder> = emptyList(),
    val query: String = "",
    /** A warned document: the explicit «anyway» the person ticked. Reset on every card. */
    val anyway: Boolean = false,
    val warned: Boolean = false,
    val step: FilingStep? = null,
    val busy: Boolean = false,
    val note: FilingNote? = null,
) {
    val card: FilingCard? get() = cards.firstOrNull()
    /** Anything for the person to do at all: otherwise the panel stays out of the way. */
    val hasWork: Boolean get() = on == true && (cards.isNotEmpty() || waiting.total > 0 || step != null)
}

class FilingController(private val backend: FilingBackend, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(FilingUi())
    val state: StateFlow<FilingUi> = _state.asStateFlow()
    private var all: List<FilingFolder> = emptyList()

    /** Another profile: nothing of the previous server stays on screen. */
    fun reset() { all = emptyList(); _state.value = FilingUi(); load() }

    fun consumeNote() = _state.update { it.copy(note = null) }

    fun load() {
        scope.launch {
            try {
                val c = backend.cards()
                val s = runCatching { backend.session() }.getOrNull() ?: FilingSessionView()
                _state.update {
                    it.copy(on = true, cards = c.cards.filter { k -> k.nonce.isNotBlank() }, later = c.counts["later"] ?: 0, waiting = s, step = s.session,
                        picking = false, anyway = false, warned = false, busy = false)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                // `filing.off` (the filer is not on here) and any other failure alike: nothing to nag about, the panel draws nothing
                _state.update { it.copy(on = false, busy = false) }
            }
        }
    }

    fun setAnyway(v: Boolean) = _state.update { it.copy(anyway = v) }

    /** A tap on a card. [pick] = the folder chosen with «another place» (or the «anyway» one). */
    fun answer(action: String, pick: FilingFolder? = null) {
        val card = _state.value.card ?: return
        if (_state.value.busy) return
        _state.update { it.copy(busy = true) }
        scope.launch {
            try {
                backend.answerCard(card.id, action, card.nonce, pick?.space, pick?.uid, _state.value.anyway)
                _state.update { it.copy(note = if (action == "approve" || action == "other") FilingNote.MOVED else FilingNote.DONE) }
                load()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val n = filingNote(e)
                _state.update { it.copy(busy = false, note = n, warned = it.warned || n == FilingNote.SENSITIVE, anyway = false) }
                if (n in setOf(FilingNote.RELOAD, FilingNote.ALREADY, FilingNote.FOLDER_GONE)) load()
            }
        }
    }

    fun openPicker() {
        val card = _state.value.card ?: return
        scope.launch {
            val spaces = (listOf(card.folder.space) + card.others.map { it.space } + card.anyway.map { it.space }).filter { it.isNotBlank() }.distinct()
            val folders = mutableListOf<FilingFolder>()
            for (sp in spaces) runCatching { backend.policy(sp) }.onSuccess { folders += FilingFolders.pickable(sp, it) }
            all = folders
            _state.update { it.copy(picking = true, query = "", choices = FilingFolders.search(all, "")) }
        }
    }

    fun setQuery(q: String) = _state.update { it.copy(query = q, choices = FilingFolders.search(all, q)) }
    fun closePicker() = _state.update { it.copy(picking = false) }

    // ---- the weekly session ----

    fun startSession() {
        if (_state.value.busy) return
        _state.update { it.copy(busy = true) }
        scope.launch {
            try {
                val s = backend.startSession()
                _state.update { it.copy(step = s, busy = false, anyway = false) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(busy = false, note = filingNote(e)) }
            }
        }
    }

    /** `yes` sends every actionable item with the fingerprint the server gave; `no`, `skip` and `stop` change nothing. */
    fun answerStep(action: String) {
        val st = _state.value.step ?: return
        if (st.closed || _state.value.busy) return
        val items = st.items.filter { it.fp.isNotBlank() && it.actionable }.map { FilingItemRef(it.id, it.fp) }
        _state.update { it.copy(busy = true) }
        scope.launch {
            try {
                val a = backend.answerStep(st.session, st.id, action, items, _state.value.anyway)
                if (action == "stop") { load(); return@launch }
                _state.update { it.copy(step = a.session, busy = false, anyway = false, note = filingOutcome(a)) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(busy = false, note = filingNote(e)) }
            }
        }
    }

    /** The closure was read: back to the cards. */
    fun closeSession() { load() }
}
