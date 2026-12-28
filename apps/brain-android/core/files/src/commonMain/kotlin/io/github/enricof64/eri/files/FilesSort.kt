// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** The folder that holds the files waiting to be sorted (`GET /v1/files/sort`): a folder of the person's own space. */
@Serializable
data class SortFolder(val space: String, val id: String, val name: String = "", /** Where it is in the space: what an upload names as its folder. */ val path: String = name)

/**
 * `GET /v1/files/sort`. [analysis] is `"on"` when the server reads new files by itself and `"off"` when it does not (the suggestions then
 * come from the file name and from where the person put similar files before). A server without the feature answers 404: [FilesBackend.sortStatus] is null.
 */
@Serializable
data class SortStatus(
    val enabled: Boolean = true,
    val analysis: String = "off",
    val folder: SortFolder? = null,
    val count: Int = 0,
    val items: List<FileItem> = emptyList(),
)

/** One place a file may go, with the reason written by the server's code (never by a model). [reasonCode] + [n] are what the app turns into a sentence. */
@Serializable
data class SortSuggestion(
    val space: String,
    @SerialName("folder_id") val folderId: String,
    @SerialName("folder_path") val folderPath: String,
    val confidence: Double = 0.0,
    @SerialName("reason_code") val reasonCode: String = "",
    val n: Int = 0,
    @SerialName("short_reason") val shortReason: String = "",
    /** Other people can see that folder: the move asks the person to confirm. */
    val shared: Boolean = false,
    val nobrain: Boolean = false,
)

@Serializable
data class SortResult(
    @SerialName("item_id") val itemId: String,
    val name: String = "",
    /** `done` (the server read it), `pending` (queued), `off` (the server does not read files). */
    val analysis: String = "",
    @SerialName("doc_info") val docInfo: DocInfo? = null,
    val suggestions: List<SortSuggestion> = emptyList(),
    val error: String? = null,
)

@Serializable
data class SortResults(val results: List<SortResult> = emptyList())

@Serializable
data class SortMoved(val item: FileItem, val space: String = "", @SerialName("folder_path") val folderPath: String = "")

/** Where a file goes: a folder by its id, or the root of [space] when [folderId] is null. */
data class SortTarget(val space: String, val folderId: String?)

/**
 * The To sort screen as logic: the files waiting, a suggestion for each, one tap to move. Nothing here moves a file by itself: [move]
 * and [moveSelected] are the person's tap. A destination that other people can see answers [Row.confirm] first and moves only after
 * the person confirms. The screen never talks to the backend.
 */
class SortController(private val backend: FilesBackend, private val locale: String? = null) {
    enum class Phase { LOADING, UNAVAILABLE, READY, FAILED }
    enum class Busy { IDLE, SUGGESTING, MOVING }

    data class Row(
        val item: FileItem,
        val suggestions: List<SortSuggestion> = emptyList(),
        /** The server answered for this file (an empty list is an answer: nothing fits). */
        val suggested: Boolean = false,
        val analysis: String = "",
        val doc: DocInfo? = null,
        val busy: Busy = Busy.IDLE,
        val error: FilesError? = null,
        /** The destination the person must confirm because other people can see it. */
        val confirm: SortTarget? = null,
    ) {
        val id: String get() = item.id
        val top: SortSuggestion? get() = suggestions.firstOrNull()
    }

    data class State(
        val phase: Phase = Phase.LOADING,
        val rows: List<Row> = emptyList(),
        val analysis: String = "off",
        /** The space the waiting files are in (their thumbnails are asked there). */
        val space: String = "",
        val error: FilesError? = null,
        val selected: Set<String> = emptySet(),
        /** Files moved in this session: the screen says so once. */
        val moved: Int = 0,
        /** A bulk move left this many files for the person to confirm one by one. */
        val needConfirm: Int = 0,
    ) {
        val count: Int get() = rows.size
        /** Rows that have no answer yet: what the "Suggest" button covers. */
        val unsuggested: List<Row> get() = rows.filter { !it.suggested && it.busy == Busy.IDLE }
    }

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()
    private val skipped = HashSet<String>()

    /** The number the badge shows, without a screen: 0 on a server without the feature or on any failure. */
    suspend fun badge(): Int = try { backend.sortStatus()?.takeIf { it.enabled }?.count ?: 0 } catch (e: CancellationException) { throw e } catch (e: FilesError) { 0 }

    /** Reads the list. A server without the feature is [Phase.UNAVAILABLE]; the answers already received for a file are kept across a refresh. */
    suspend fun load() {
        _state.update { if (it.phase == Phase.READY) it else it.copy(phase = Phase.LOADING, error = null) }
        val s = try { backend.sortStatus() } catch (e: CancellationException) { throw e } catch (e: FilesError) {
            _state.update { it.copy(phase = Phase.FAILED, error = e) }; return
        }
        if (s == null || !s.enabled) { _state.update { it.copy(phase = Phase.UNAVAILABLE) }; return }
        _state.update { cur ->
            val old = cur.rows.associateBy { it.id }
            val rows = s.items.filter { it.id !in skipped }.map { old[it.id]?.copy(item = it, busy = Busy.IDLE) ?: Row(it, doc = it.doc) }
            cur.copy(phase = Phase.READY, rows = rows, analysis = s.analysis, space = s.folder?.space.orEmpty(), error = null, selected = cur.selected.filter { id -> rows.any { it.id == id } }.toSet())
        }
    }

    /** Makes the folder (once) when a file is about to be put there on purpose. */
    suspend fun open(): SortFolder? = try { backend.sortOpen(locale).folder } catch (e: CancellationException) { throw e } catch (e: FilesError) { null }

    /** Asks for a suggestion for [ids] (default: every file still without an answer), 20 at a time. Reading the files is the server's own work: a `pending` answer means ask again later. */
    suspend fun suggest(ids: List<String>? = null) {
        val want = ids ?: _state.value.unsuggested.map { it.id }
        for (chunk in want.chunked(20)) {
            patch(chunk) { it.copy(busy = Busy.SUGGESTING, error = null) }
            try {
                val out = backend.sortSuggest(chunk).associateBy { it.itemId }
                _state.update { st ->
                    st.copy(rows = st.rows.map { r ->
                        val a = out[r.id]
                        when {
                            r.id !in chunk -> r
                            a == null || a.error != null -> r.copy(busy = Busy.IDLE, suggested = true, error = FilesError.NotFound())
                            else -> r.copy(busy = Busy.IDLE, suggested = true, suggestions = a.suggestions, analysis = a.analysis, doc = a.docInfo ?: r.doc)
                        }
                    })
                }
            } catch (e: CancellationException) { throw e } catch (e: FilesError) {
                patch(chunk) { it.copy(busy = Busy.IDLE, error = e) }
            }
        }
    }

    /** The person's tap on a suggestion. */
    suspend fun move(id: String, s: SortSuggestion, confirmed: Boolean = false): Boolean = moveTo(id, SortTarget(s.space, s.folderId), confirmed)

    /** The person's tap on a folder of their choice (the picker). */
    suspend fun moveTo(id: String, target: SortTarget, confirmed: Boolean = false): Boolean {
        if (_state.value.rows.none { it.id == id }) return false
        patch(listOf(id)) { it.copy(busy = Busy.MOVING, error = null, confirm = null) }
        return try {
            backend.sortMove(id, target.space, target.folderId, confirmed)
            _state.update { st -> st.copy(rows = st.rows.filter { it.id != id }, selected = st.selected - id, moved = st.moved + 1) }
            true
        } catch (e: CancellationException) { throw e } catch (e: FilesError) {
            if (e is FilesError.Other && e.code == "confirm_audience") patch(listOf(id)) { it.copy(busy = Busy.IDLE, confirm = target) }
            else patch(listOf(id)) { it.copy(busy = Busy.IDLE, error = e) }
            false
        }
    }

    /** "Not now": the file stays in To sort, out of this list until the screen is opened again. */
    fun skip(id: String) {
        skipped += id
        _state.update { st -> st.copy(rows = st.rows.filter { it.id != id }, selected = st.selected - id) }
    }

    fun toggle(id: String) = _state.update { it.copy(selected = if (id in it.selected) it.selected - id else it.selected + id) }
    fun clearSelection() = _state.update { it.copy(selected = emptySet()) }
    fun selectAllSuggested() = _state.update { st -> st.copy(selected = st.rows.filter { it.top != null }.map { it.id }.toSet()) }

    /**
     * Moves every selected file to its top suggestion. A destination other people can see is NOT taken in bulk: those files stay and
     * [State.needConfirm] says how many wait for a one-by-one confirmation. Files without a suggestion stay too.
     */
    suspend fun moveSelected() {
        var left = 0
        for (r in _state.value.rows.filter { it.id in _state.value.selected }) {
            val t = r.top
            if (t == null) continue
            if (t.shared) { left++; continue }
            move(r.id, t)
        }
        _state.update { it.copy(needConfirm = left, selected = emptySet()) }
    }

    fun dismissNotice() = _state.update { it.copy(moved = 0, needConfirm = 0) }

    private fun patch(ids: List<String>, f: (Row) -> Row) = _state.update { st -> st.copy(rows = st.rows.map { if (it.id in ids) f(it) else it }) }
}
