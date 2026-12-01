// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.notes.data.Folder
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.data.NoteQuery
import io.github.enricof64.eri.notes.data.NoteStore
import io.github.enricof64.eri.notes.sync.NoteTitles
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.FlowPreview
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.debounce
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** The list: search, folders, favorites. Always read from the phone's database. */
data class ListState(
    val notes: List<LocalNote> = emptyList(),
    val folders: List<Folder> = emptyList(),
    val query: NoteQuery = NoteQuery(),
    val loaded: Boolean = false,
    /** Drawer counts: every note, favorites, notes without folder. */
    val totalCount: Int = 0,
    val favoriteCount: Int = 0,
    val unfiledCount: Int = 0,
)

@OptIn(FlowPreview::class, ExperimentalCoroutinesApi::class)
class NotesListViewModel(
    private val store: NoteStore,
    /** A note changed on the phone: sync it soon. */
    private val onLocalChange: () -> Unit,
    private val clock: () -> Long,
    private val newId: () -> String,
) : ViewModel() {
    private val query = MutableStateFlow(NoteQuery())
    private val _state = MutableStateFlow(ListState())
    val state: StateFlow<ListState> = _state.asStateFlow()

    init {
        viewModelScope.launch {
            // Typing in the search box re-queries at most every 150 ms; a store change at once.
            combine(store.changes, query.debounce(150)) { _, q -> q }.collectLatest { q ->
                val notes = store.list(q)
                val folders = store.folders()
                val all = if (q == NoteQuery()) notes else store.list(NoteQuery())
                // `q` is the debounced query, up to 150 ms behind the keys: the text the person typed since is NOT overwritten
                // (writing it back reset the field to a stale value and a fast typist lost or reordered characters).
                _state.update { cur ->
                    ListState(notes, folders, q.copy(text = cur.query.text), loaded = true, totalCount = all.size,
                        favoriteCount = all.count { it.favorite }, unfiledCount = all.count { it.category.isEmpty() })
                }
            }
        }
    }

    fun search(text: String) {
        query.update { it.copy(text = text) }
        _state.update { it.copy(query = it.query.copy(text = text)) }
    }

    /** null = all notes; "" = without folder. Leaves the favorites filter. */
    fun showFolder(path: String?) = query.update { it.copy(folder = path, favoritesOnly = false) }

    fun showFavorites() = query.update { it.copy(folder = null, favoritesOnly = true) }

    /** A new note (in the folder on screen); shared text becomes its content. Returns its local id. */
    suspend fun newNote(text: String = "", category: String? = null): String {
        val now = clock()
        val note = LocalNote(
            localId = newId(),
            title = NoteTitles.fromContent(text),
            content = text,
            category = category ?: query.value.folder.orEmpty(),
            favorite = query.value.favoritesOnly,
            modified = now,
            dirty = true,
            rev = 1,
        )
        store.insert(note)
        if (text.isNotBlank()) onLocalChange()
        return note.localId
    }
}

/** The autosave indicator. */
enum class SaveState {
    /** Typing: not on the phone's disk yet (a few hundred ms). */
    EDITING,
    /** Saved on the phone, waiting for the server. */
    PENDING,
    /** The server has this version. */
    SYNCED,
}

data class EditorState(
    val note: LocalNote? = null,
    val text: String = "",
    val save: SaveState = SaveState.SYNCED,
    val preview: Boolean = false,
    /** The note was deleted (here or, while open, on the server): the editor closes. */
    val gone: Boolean = false,
    /**
     * Bumped when [text] changes NOT because of the text field (first load, a
     * server version, a checkbox, dictation): only then does the field take
     * [text] over. A field fed back from a state flow loses keystrokes.
     */
    val externalRev: Int = 0,
)

/**
 * One open note. Every keystroke updates [EditorState.text] at once and is
 * written to the phone's database [debounceMs] later (marked dirty, `rev`
 * bumped); a change coming from the server is shown only when the user has
 * nothing unsaved, so a sync never overwrites what is being typed.
 */
class EditorViewModel(
    private val store: NoteStore,
    private val localId: String,
    private val onLocalChange: () -> Unit,
    private val clock: () -> Long,
    /** Where the last save runs when the editor closes (outlives this view model). */
    private val persistScope: CoroutineScope,
    private val debounceMs: Long = 600,
) : ViewModel() {
    private val _state = MutableStateFlow(EditorState())
    val state: StateFlow<EditorState> = _state.asStateFlow()

    private var saveJob: Job? = null
    private var unsaved = false

    init {
        viewModelScope.launch {
            store.changes.collectLatest { reload() }
        }
    }

    private suspend fun reload() {
        val n = store.get(localId)
        if (n == null || n.deleted) {
            _state.update { it.copy(note = n, gone = true) }
            return
        }
        _state.update { s ->
            // first load, or nothing unsaved on screen: show the stored text (maybe the server's)
            val text = if (s.note == null || !unsaved) n.content else s.text
            val rev = if (s.note == null || text != s.text) s.externalRev + 1 else s.externalRev
            s.copy(note = n, text = text, externalRev = rev, save = if (unsaved) SaveState.EDITING else if (n.dirty) SaveState.PENDING else SaveState.SYNCED)
        }
    }

    fun onText(text: String) = setText(text, external = false)

    private fun setText(text: String, external: Boolean) {
        val n = _state.value.note ?: return
        if (n.readonly || text == _state.value.text) return
        unsaved = true
        _state.update { it.copy(text = text, save = SaveState.EDITING, externalRev = it.externalRev + if (external) 1 else 0) }
        saveJob?.cancel()
        saveJob = viewModelScope.launch {
            delay(debounceMs)
            save()
        }
    }

    /** Writes what is on screen now (closing the editor, leaving the app). */
    fun flush() {
        if (!unsaved) return
        saveJob?.cancel()
        persistScope.launch { save() }
    }

    private suspend fun save() {
        val text = _state.value.text
        store.update(localId) { cur ->
            if (cur.content == text) null
            else cur.copy(
                content = text,
                // a conflict copy keeps its «(conflict …)» title until resolved
                title = if (cur.conflict) cur.title else NoteTitles.fromContent(text),
                dirty = true,
                rev = cur.rev + 1,
                modified = clock(),
            )
        }
        if (_state.value.text == text) unsaved = false
        reload()
        onLocalChange()
    }

    private fun edit(change: (LocalNote) -> LocalNote) {
        viewModelScope.launch {
            if (unsaved) { saveJob?.cancel(); save() }
            store.update(localId) { cur -> change(cur).copy(dirty = true, rev = cur.rev + 1, modified = clock()) }
            onLocalChange()
        }
    }

    fun toggleFavorite() = edit { it.copy(favorite = !it.favorite) }

    fun setCategory(category: String) {
        val c = category.split('/').map { it.trim() }.filter { it.isNotEmpty() && it != "." && it != ".." }.joinToString("/")
        edit { it.copy(category = c) }
    }

    /** The conflict copy has been looked at: no badge any more (it stays a normal note). */
    fun resolveConflict() = edit { it.copy(conflict = false, title = NoteTitles.fromContent(it.content).ifBlank { it.title }) }

    fun togglePreview() = _state.update { it.copy(preview = !it.preview) }

    fun toggleCheck(line: Int) = setText(Checklists.toggle(_state.value.text, line), external = true)

    /** Appends dictated text at the end of the note (its own paragraph). */
    fun appendText(text: String) {
        val t = text.trim()
        if (t.isEmpty()) return
        val cur = _state.value.text
        setText(if (cur.isBlank()) t else cur.trimEnd() + "\n\n" + t, external = true)
    }

    /** Deletes the note: a tombstone the next sync sends to the server (a never-synced note just goes). */
    fun delete() {
        viewModelScope.launch {
            saveJob?.cancel()
            unsaved = false
            val n = store.get(localId) ?: return@launch
            if (n.remoteId == null) store.purge(localId)
            else {
                store.update(localId) { it.copy(deleted = true, dirty = true, rev = it.rev + 1) }
                onLocalChange()
            }
        }
    }

    /** Leaving the editor: save; a note left empty and never synced is discarded. */
    fun close() {
        persistScope.launch {
            if (unsaved) { saveJob?.cancel(); save() }
            val n = store.get(localId) ?: return@launch
            if (n.remoteId == null && n.content.isBlank() && !n.deleted) store.purge(localId)
        }
    }
}
