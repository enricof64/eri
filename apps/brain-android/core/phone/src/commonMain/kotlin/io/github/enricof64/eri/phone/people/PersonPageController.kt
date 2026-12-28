// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.people

import io.github.enricof64.eri.phone.domain.PersonHeatmap
import io.github.enricof64.eri.shared.model.CallerContact
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.PeopleTransport
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject

/** One part of the page. A part the server has switched off ([Off]) disappears alone; the others stay. */
sealed interface Part<out T> {
    data object Loading : Part<Nothing>
    data class Ready<T>(val value: T) : Part<T>
    /** 404 / 403: not switched on for this person, or not for a work space. Nothing to complain about. */
    data object Off : Part<Nothing>
    data class Failed(val offline: Boolean) : Part<Nothing>
}

/** A short line the screen turns into a toast (the person's own tap, its result). */
sealed interface PersonNotice {
    data object Saved : PersonNotice
    data object Failed : PersonNotice
    data object Offline : PersonNotice
}

data class MergeState(val other: PeopleDirectory.Person, val winnerId: Long, val loserId: Long, val preview: PersonPage.MergeReport?, val busy: Boolean, val done: Boolean, val refused: Boolean)

data class PersonPageUi(
    val personId: Long,
    val card: Part<CallerContact> = Part.Loading,
    /** The card on screen is the saved copy, saved at this time (millis); null = fresh from the server. */
    val cachedAt: Long? = null,
    val tree: Part<PersonPage.TreeView> = Part.Loading,
    val interactions: Part<List<PersonPage.Interaction>> = Part.Loading,
    val kind: String = "",
    val commitments: Part<PersonPage.Commitments> = Part.Loading,
    val heat: Part<PersonPage.Heat> = Part.Loading,
    val heatYear: Int = 0,
    val heatKinds: Set<String> = emptySet(),
    val photos: Part<PersonPage.Photos> = Part.Loading,
    val duplicates: Part<List<PeopleDirectory.Group>>? = null,
    /** The people of the list, for the picker of «add a relation» (loaded when the form opens). */
    val people: Part<List<PeopleDirectory.Person>>? = null,
    val merge: MergeState? = null,
    val busy: Boolean = false,
    val notice: PersonNotice? = null,
) {
    val summary: PersonPage.Summary? get() = (card as? Part.Ready)?.value?.summary?.let {
        PersonPage.Summary(it.text?.takeIf { t -> t.isNotBlank() }, it.pinned, !it.pinned, it.stale, it.generatedAt)
    }
}

/** The saved copy of a card (private text: the host keeps it in encrypted storage, per profile). */
interface PersonPageCache {
    fun get(personId: Long): Pair<String, Long>?
    fun put(personId: Long, cardJson: String)
}

/**
 * The person page: loads each part on its own (a part that fails or is off never takes the others down), keeps the saved copy of the
 * card for offline, and carries out the person's own taps. **Nothing writes by itself**: confirming a proposal, pinning a summary,
 * marking «this is me» and merging are one call each, started by a tap; a merge always previews first and needs a second tap.
 */
class PersonPageController(
    personId: Long,
    private val transport: PeopleTransport,
    private val scope: CoroutineScope,
    private val today: () -> String,
    private val year: () -> Int,
    private val now: () -> Long,
    private val lang: () -> String = { "en" },
    private val cache: PersonPageCache? = null,
) {
    private val _state = MutableStateFlow(PersonPageUi(personId, heatYear = year()))
    val state: StateFlow<PersonPageUi> = _state.asStateFlow()
    val id: Long = personId
    private var started = false
    private var relationRows: List<PersonPage.RelRow>? = null
    private var directory: List<PeopleDirectory.Person> = emptyList()
    private var heatJob: Job? = null

    /** The first load, once. A locked phone never calls this: the page then holds back what is private. */
    fun start() {
        if (started) return
        started = true
        cache?.get(id)?.let { (raw, at) ->
            runCatching { kotlinx.serialization.json.Json.parseToJsonElement(raw) }.getOrNull()?.let { j ->
                _state.update { it.copy(card = Part.Ready(PersonPage.card(j, id)), cachedAt = at) }
            }
        }
        refresh()
    }

    fun refresh() {
        scope.launch { loadCard() }
        scope.launch { loadTree() }
        scope.launch { loadInteractions() }
        scope.launch { loadCommitments() }
        loadHeat()
        scope.launch { loadPhotos() }
    }

    fun consumeNotice() = _state.update { it.copy(notice = null) }

    private suspend fun <T> part(path: String, read: (JsonElement) -> T): Part<T> = try {
        Part.Ready(read(transport.get(path)))
    } catch (e: CancellationException) {
        throw e
    } catch (e: BrainApiException) {
        if (e.status == 404 || e.status == 403) Part.Off else Part.Failed(e.isNetwork)
    } catch (e: Exception) {
        Part.Failed(false)
    }

    private suspend fun loadCard() {
        try {
            val j = transport.get(PeoplePaths.card(id, today()))
            cache?.put(id, j.toString())
            _state.update { it.copy(card = Part.Ready(PersonPage.card(j, id)), cachedAt = null) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // keep the saved copy when there is one; otherwise say why there is none
            _state.update { s ->
                if (s.card is Part.Ready) s
                else s.copy(card = if (e is BrainApiException && (e.status == 404 || e.status == 403)) Part.Off else Part.Failed((e as? BrainApiException)?.isNetwork == true))
            }
        }
    }

    private suspend fun loadTree() { val p = part(PeoplePaths.tree(id)) { PersonPage.tree(it) }; _state.update { it.copy(tree = p) } }
    private suspend fun loadInteractions() { val p = part(PeoplePaths.interactions(id)) { PersonPage.interactions(it) }; _state.update { it.copy(interactions = p) } }
    private suspend fun loadCommitments() {
        val p = part(PeoplePaths.commitments(id)) { PersonPage.commitments(PersonPage.commitmentRows(it), today()) }
        _state.update { it.copy(commitments = p) }
    }
    private suspend fun loadPhotos() { val p = part(PeoplePaths.photos(id)) { PersonPage.photos(it) }; _state.update { it.copy(photos = p) } }

    private fun loadHeat() {
        heatJob?.cancel()
        val s = _state.value
        heatJob = scope.launch {
            val p = part(PeoplePaths.heatmap(id, s.heatYear, s.heatKinds)) { PersonPage.heat(it, s.heatYear) }
            _state.update { it.copy(heat = p) }
        }
    }

    fun setHeatYear(y: Int) { _state.update { it.copy(heatYear = y, heat = Part.Loading) }; loadHeat() }
    fun toggleHeatKind(k: String) {
        _state.update { it.copy(heatKinds = if (k in it.heatKinds) it.heatKinds - k else it.heatKinds + k, heat = Part.Loading) }
        loadHeat()
    }
    fun setKind(k: String) = _state.update { it.copy(kind = if (it.kind == k) "" else k) }

    // ── the person's own taps ────────────────────────────────────────────────────

    private fun act(after: suspend () -> Unit = {}, call: suspend () -> Unit) {
        if (_state.value.busy) return
        _state.update { it.copy(busy = true) }
        scope.launch {
            try {
                call()
                _state.update { it.copy(notice = PersonNotice.Saved) }
                after()
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                _state.update { it.copy(notice = if (e.isNetwork) PersonNotice.Offline else PersonNotice.Failed) }
            } catch (e: Exception) {
                _state.update { it.copy(notice = PersonNotice.Failed) }
            } finally {
                _state.update { it.copy(busy = false) }
            }
        }
    }

    /** The model writes a new summary from the CRM (a regeneration never touches a text the person pinned). */
    fun regenerateSummary() = act({ loadCard() }) {
        transport.send("POST", PeoplePaths.regenerate(id), buildJsonObject { put("lang", JsonPrimitive(lang())); put("force", JsonPrimitive(true)) })
    }

    /** The person's own text, pinned. An empty text is not a save: it is [clearSummary]. */
    fun saveSummary(text: String) {
        val t = text.trim()
        if (t.isEmpty()) return clearSummary()
        act({ loadCard() }) { transport.send("PUT", PeoplePaths.summary(id), buildJsonObject { put("text", JsonPrimitive(t.take(4000))) }) }
    }

    fun clearSummary() = act({ loadCard() }) { transport.send("DELETE", PeoplePaths.summary(id)) }

    /** Gives a pinned text back to the job (the text stays until the next regeneration). */
    fun unpinSummary() = act({ loadCard() }) { transport.send("PUT", PeoplePaths.summary(id), buildJsonObject { put("pinned", JsonPrimitive(false)) }) }

    private suspend fun rows(): List<PersonPage.RelRow> =
        relationRows ?: PersonPage.relationRows(transport.get(PeoplePaths.RELATIONS)).also { relationRows = it }

    private suspend fun reloadRelations() { relationRows = null; loadTree(); loadCard() }

    fun confirmRelation(e: PersonPage.TreeEntry) = act({ reloadRelations() }) {
        val rid = PersonPage.findRelationId(rows(), e.personId, e.rel, id) ?: throw IllegalStateException("gone")
        transport.send("POST", PeoplePaths.confirmRelation(rid), buildJsonObject { })
    }

    fun removeRelation(e: PersonPage.TreeEntry) = act({ reloadRelations() }) {
        val rid = PersonPage.findRelationId(rows(), e.personId, e.rel, id) ?: throw IllegalStateException("gone")
        transport.send("DELETE", PeoplePaths.relation(rid))
    }

    /** What the accepted relations imply, written as proposals (nothing becomes a relation until a tap confirms it). */
    fun proposeRelations() = act({ reloadRelations() }) { transport.send("POST", PeoplePaths.PROPOSE, buildJsonObject { }) }

    fun addRelation(otherId: Long, type: String, side: String?) {
        val body = PersonPage.relationBody(id, otherId, type, side) ?: return
        act({ reloadRelations() }) { transport.send("POST", PeoplePaths.ADD_RELATION, body) }
    }

    /** The short text of an entry the ingest wrote; an empty text clears it. */
    fun saveInteractionText(interactionId: Long, text: String) = act({ loadInteractions() }) {
        transport.send("PATCH", PeoplePaths.interaction(interactionId), buildJsonObject { put("description", JsonPrimitive(text.trim().take(300))) })
    }

    /** `open` confirms a proposal, `done` closes, `dismissed` drops: only a person's tap. */
    fun setCommitment(commitmentId: Long, status: String) = act({ loadCommitments(); loadCard() }) {
        transport.send("PATCH", PeoplePaths.commitment(commitmentId), buildJsonObject { put("status", JsonPrimitive(status)) })
    }

    /** «This is me»: marks this contact as the owner, or clears the mark. The server moves a previous mark. */
    fun setSelf(on: Boolean) = act({ loadCard() }) { transport.send(if (on) "POST" else "DELETE", PeoplePaths.self(id), if (on) buildJsonObject { } else null) }

    /** The list the relation picker searches (this person left out), once. */
    fun loadPeople() {
        if (_state.value.people != null) return
        _state.update { it.copy(people = Part.Loading) }
        scope.launch {
            val p = part(PeoplePaths.contacts("", 500)) { j -> PeopleDirectory.people(j).filter { it.id != id } }
            _state.update { it.copy(people = p) }
        }
    }

    // ── duplicates and the merge ─────────────────────────────────────────────────

    /** The contacts and the number index, then the groups that include this person. Nothing is merged from here. */
    fun findDuplicates() {
        _state.update { it.copy(duplicates = Part.Loading) }
        scope.launch {
            val p: Part<List<PeopleDirectory.Group>> = try {
                directory = PeopleDirectory.people(transport.get(PeoplePaths.contacts("", 500)))
                val phones = try { PeopleDirectory.phoneKeys(transport.get(PeoplePaths.CALLER_INDEX)) } catch (e: CancellationException) { throw e } catch (e: Exception) { emptyList() }
                Part.Ready(PeopleDirectory.duplicates(directory, phones).filter { g -> g.members.any { it.id == id } })
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                if (e.status == 404 || e.status == 403) Part.Off else Part.Failed(e.isNetwork)
            } catch (e: Exception) {
                Part.Failed(false)
            }
            _state.update { it.copy(duplicates = p) }
        }
    }

    /** Which card stays: the richer one by default ([PeopleDirectory.richness]); the person may flip it before confirming. */
    fun previewMerge(other: PeopleDirectory.Person, keepThis: Boolean) {
        val winner = if (keepThis) id else other.id
        val loser = if (keepThis) other.id else id
        _state.update { it.copy(merge = MergeState(other, winner, loser, null, busy = true, done = false, refused = false)) }
        scope.launch {
            try {
                val r = PersonPage.mergeReport(transport.send("POST", PeoplePaths.MERGE, PersonPage.mergeBody(winner, loser, confirm = false)))
                _state.update { s -> s.copy(merge = s.merge?.copy(preview = r, busy = false, refused = r == null)) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { s -> s.copy(merge = s.merge?.copy(busy = false, refused = true)) }
            }
        }
    }

    fun cancelMerge() = _state.update { it.copy(merge = null) }

    /** The second tap: the merge itself, once. It needs the preview that was shown. */
    fun confirmMerge() {
        val m = _state.value.merge ?: return
        if (m.preview == null || m.busy || m.done) return
        _state.update { it.copy(merge = m.copy(busy = true)) }
        scope.launch {
            try {
                val r = PersonPage.mergeReport(transport.send("POST", PeoplePaths.MERGE, PersonPage.mergeBody(m.winnerId, m.loserId, confirm = true)))
                _state.update { s -> s.copy(merge = s.merge?.copy(busy = false, done = r?.merged == true, refused = r?.merged != true), duplicates = null) }
                if (r?.merged == true) { relationRows = null; refresh() }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { s -> s.copy(merge = s.merge?.copy(busy = false, refused = true)) }
            }
        }
    }
}

/** The search that leads to a person: a debounced query on the contacts list. Not an address book; a way to the page. */
class PeopleSearchController(
    private val transport: PeopleTransport,
    private val scope: CoroutineScope,
    private val debounceMs: Long = 250,
) {
    data class Ui(val query: String = "", val list: Part<List<PeopleDirectory.Person>> = Part.Loading)

    private val _state = MutableStateFlow(Ui())
    val state: StateFlow<Ui> = _state.asStateFlow()
    private var job: Job? = null
    private var started = false

    fun start() { if (!started) { started = true; load("") } }

    fun setQuery(q: String) {
        _state.update { it.copy(query = q) }
        load(q)
    }

    private fun load(q: String) {
        job?.cancel()
        job = scope.launch {
            if (q.isNotBlank()) kotlinx.coroutines.delay(debounceMs)
            val p: Part<List<PeopleDirectory.Person>> = try {
                Part.Ready(PeopleDirectory.people(transport.get(PeoplePaths.contacts(q, 60))).sortedBy { it.name.lowercase() })
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                if (e.status == 404 || e.status == 403) Part.Off else Part.Failed(e.isNetwork)
            } catch (e: Exception) {
                Part.Failed(false)
            }
            _state.update { it.copy(list = p) }
        }
    }
}
