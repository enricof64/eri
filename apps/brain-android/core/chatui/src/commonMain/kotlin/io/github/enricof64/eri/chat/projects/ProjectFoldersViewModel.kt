// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.projects

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.data.ProjectFolderSource
import io.github.enricof64.eri.shared.history.FilePreview
import io.github.enricof64.eri.shared.history.FolderPicker
import io.github.enricof64.eri.shared.history.FolderPickerState
import io.github.enricof64.eri.shared.history.FolderScope
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.shared.history.ProjectFileEntry
import io.github.enricof64.eri.shared.history.ProjectFolderRef
import io.github.enricof64.eri.shared.history.ReindexStatus
import io.github.enricof64.eri.shared.history.SaveToProjectRequest
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** "File del progetto" / "File della chat": one folder (or sub-folder) of a project or a chat (SPEC §21.11). */
data class ProjectFilesUi(
    val scope: FolderScope,
    val projectName: String,
    val folders: List<ProjectFolderRef> = emptyList(),
    val folder: Int = 0,
    /** Current path ("" until the first answer: the folder itself). */
    val path: String = "",
    val entries: List<ProjectFileEntry> = emptyList(),
    val loading: Boolean = true,
    val error: String? = null,
    val reindex: ReindexStatus? = null,
    /** The POST of a refresh is in flight. */
    val reindexStarting: Boolean = false,
) {
    /** Root of the current project folder. */
    val root: String get() = folders.firstOrNull { it.index == folder }?.path?.let { FolderPicker.normalize(it) } ?: ""
    /** A sub-folder is open: "up" is possible. */
    val inSubFolder: Boolean get() = root.isNotEmpty() && path.isNotEmpty() && FolderPicker.normalize(path) != root
    /** Provider of the current folder (SPEC §21.10). */
    val provider: String get() = folders.firstOrNull { it.index == folder }?.provider ?: KnowledgeFolder.PROVIDER_NEXTCLOUD
    /** The index refresh concerns Nextcloud folders only. */
    val canReindex: Boolean get() = folders.isEmpty() || folders.any { it.provider == KnowledgeFolder.PROVIDER_NEXTCLOUD }
}

/** The first level of a project's folder, inline in the project page («Cartelle e file»). */
data class FolderPanelUi(
    val scope: FolderScope,
    val folder: Int = 0,
    val entries: List<ProjectFileEntry> = emptyList(),
    val loading: Boolean = true,
    val error: String? = null,
)

data class PreviewUi(val path: String, val loading: Boolean = true, val preview: FilePreview? = null, val error: String? = null)

/** "Salva nella cartella del progetto": the dry run to confirm, then the write. */
data class SaveUi(
    val conversationId: String,
    val messageId: String,
    val folder: String = "",
    val filename: String = "",
    val exists: Boolean = false,
    val loading: Boolean = true,
    val saving: Boolean = false,
    val error: String? = null,
)

data class ProjectFoldersState(
    /** The picker dialog, while open. */
    val picker: FolderPickerState? = null,
    /** Whether an owner's account has a provider ("" = the caller); missing = not asked yet. */
    val configured: Map<String, Boolean> = emptyMap(),
    val files: ProjectFilesUi? = null,
    val panel: FolderPanelUi? = null,
    val preview: PreviewUi? = null,
    val save: SaveUi? = null,
) {
    fun isConfigured(owner: String?): Boolean? = configured[owner.orEmpty()]
}

sealed interface ProjectFoldersEvent {
    data class Saved(val folder: String, val filename: String, val link: String?) : ProjectFoldersEvent
    data object ReindexStarted : ProjectFoldersEvent
    data class Failed(val message: String) : ProjectFoldersEvent
}

/**
 * Project folders (SPEC §21.7): the picker of the project settings, the
 * "File del progetto" screen, file preview, index refresh and saving an answer
 * into the project folder. One per profile.
 */
class ProjectFoldersViewModel(
    private val source: ProjectFolderSource,
    private val describe: (Throwable) -> String,
    private val searchDebounceMs: Long = 300,
    private val reindexPollMs: Long = 3000,
    private val reindexPollMax: Int = 60,
) : ViewModel() {

    private val _state = MutableStateFlow(ProjectFoldersState())
    val state: StateFlow<ProjectFoldersState> = _state.asStateFlow()

    private val _events = MutableSharedFlow<ProjectFoldersEvent>(extraBufferCapacity = 4)
    val events: SharedFlow<ProjectFoldersEvent> = _events.asSharedFlow()

    private val asking = mutableSetOf<String>()
    private var pickerJob: Job? = null
    private var filesJob: Job? = null
    private var pollJob: Job? = null

    private fun fail(e: Exception) = _events.tryEmit(ProjectFoldersEvent.Failed(describe(e)))

    // ── provider available? ─────────────────────────────────────────────────

    /** Asks once per owner whether the field can be shown (`configured`). */
    fun checkConfigured(owner: String?) {
        val key = owner.orEmpty()
        if (_state.value.configured.containsKey(key) || !asking.add(key)) return
        viewModelScope.launch {
            val ok = try {
                source.folders(owner, "/", null).let { l -> l.configured || l.providers.any { it.configured } }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                false     // an older server (404) or no connector: no field
            }
            _state.update { it.copy(configured = it.configured + (key to ok)) }
            asking.remove(key)
        }
    }

    // ── picker ──────────────────────────────────────────────────────────────

    fun openPicker(owner: String?, selected: List<KnowledgeFolder>) {
        _state.update { it.copy(picker = FolderPicker.start(owner, selected)) }
        loadPicker(debounce = false)
    }

    fun pickerBrowse(path: String) = updatePicker { FolderPicker.browse(it, path) }.also { loadPicker(false) }
    fun pickerUp() = updatePicker { FolderPicker.up(it) }.also { loadPicker(false) }
    fun pickerSearch(query: String) {
        if (query.isBlank()) { pickerBrowse(_state.value.picker?.path ?: "/"); return }
        updatePicker { FolderPicker.search(it, query) }
        loadPicker(debounce = true)
    }
    fun pickerChoose(path: String? = null) = updatePicker { s -> if (path == null) FolderPicker.choose(s) else FolderPicker.choose(s, path) }
    fun pickerRemove(path: String) = updatePicker { FolderPicker.remove(it, path) }
    fun pickerRemove(folder: KnowledgeFolder) = updatePicker { FolderPicker.remove(it, folder) }
    /** Browse another source (Nextcloud / server folders); a not connected one says how to connect it. */
    fun pickerProvider(provider: String) = updatePicker { FolderPicker.switchProvider(it, provider) }.also { loadPicker(false) }

    /** Closes the picker; returns the chosen folders (the dialog applies them on "Done"). */
    fun closePicker(): List<KnowledgeFolder> {
        val sel = _state.value.picker?.selected.orEmpty()
        pickerJob?.cancel()
        _state.update { it.copy(picker = null) }
        return sel
    }

    private fun updatePicker(f: (FolderPickerState) -> FolderPickerState) =
        _state.update { s -> s.picker?.let { s.copy(picker = f(it)) } ?: s }

    private fun loadPicker(debounce: Boolean) {
        val p = _state.value.picker ?: return
        if (!p.loading) return
        val path = p.path
        val query = p.query.trim()
        pickerJob?.cancel()
        pickerJob = viewModelScope.launch {
            if (debounce) delay(searchDebounceMs)
            try {
                val l = source.folders(p.owner, path, query.ifEmpty { null },
                    p.provider.takeIf { it != KnowledgeFolder.PROVIDER_NEXTCLOUD })
                updatePicker { FolderPicker.loaded(it, path, query, l) }
                val ok = l.configured || l.providers.any { it.configured }
                _state.update { it.copy(configured = it.configured + (p.owner.orEmpty() to ok)) }
                // the source asked for is not available here (e.g. no Nextcloud): the first one that is,
                // until the user picks a source (then it stays, with how to connect it)
                _state.value.picker?.let { cur ->
                    FolderPicker.autoProvider(cur)?.let { next ->
                        updatePicker { FolderPicker.switchProvider(it, next, auto = true) }
                        loadPicker(false)
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                updatePicker { FolderPicker.failed(it, path, query, describe(e)) }
            }
        }
    }

    // ── "File del progetto" ─────────────────────────────────────────────────

    fun openFiles(project: HistoryProject, folder: Int = 0, path: String? = null) =
        openFiles(FolderScope.project(project.id), project.name, folder, path)

    /** The files of [scope]; [title] names it in the top bar. */
    fun openFiles(scope: FolderScope, title: String, folder: Int = 0, path: String? = null) {
        _state.update { it.copy(files = ProjectFilesUi(scope, title)) }
        loadFiles(folder = folder, path = path)
        refreshReindex()
    }

    // ── «Cartelle e file» in the project page ───────────────────────────────

    /** The first level of [folder] of a project, shown under its folder chips. */
    fun loadPanel(scope: FolderScope, folder: Int = 0) {
        _state.update { it.copy(panel = FolderPanelUi(scope, folder)) }
        viewModelScope.launch {
            try {
                val r = source.files(scope, folder, null)
                _state.update { s ->
                    if (s.panel?.scope != scope || s.panel.folder != folder) s
                    else s.copy(panel = s.panel.copy(entries = r.entries.sortedWith(compareBy({ !it.isDir }, { it.name.lowercase() })),
                        loading = false))
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { s -> if (s.panel?.scope != scope) s else s.copy(panel = s.panel.copy(loading = false, error = describe(e))) }
            }
        }
    }

    fun closeFiles() {
        filesJob?.cancel(); pollJob?.cancel()
        _state.update { it.copy(files = null, preview = null) }
    }

    fun openFolder(index: Int) = loadFiles(folder = index, path = null)

    fun openPath(path: String) = loadFiles(folder = _state.value.files?.folder ?: 0, path = path)

    fun up() {
        val f = _state.value.files ?: return
        if (!f.inSubFolder) return
        val parent = FolderPicker.parentOf(f.path) ?: return
        loadFiles(f.folder, if (FolderPicker.normalize(parent) == f.root) null else parent)
    }

    fun retryFiles() {
        val f = _state.value.files ?: return
        loadFiles(f.folder, f.path.takeIf { f.inSubFolder })
    }

    private fun loadFiles(folder: Int, path: String?) {
        val f = _state.value.files ?: return
        _state.update { s -> s.copy(files = s.files?.copy(folder = folder, loading = true, error = null)) }
        filesJob?.cancel()
        filesJob = viewModelScope.launch {
            try {
                val r = source.files(f.scope, folder, path)
                _state.update { s ->
                    s.copy(files = s.files?.copy(folders = r.folders, folder = r.folder, path = r.path,
                        entries = r.entries.sortedWith(compareBy({ !it.isDir }, { it.name.lowercase() })),
                        loading = false, error = null))
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { s -> s.copy(files = s.files?.copy(loading = false, error = describe(e))) }
            }
        }
    }

    // ── preview ─────────────────────────────────────────────────────────────

    /** [provider] null = the one of the folder being browsed. */
    fun preview(projectId: String, path: String, provider: String? = null) = preview(FolderScope.project(projectId), path, provider)

    fun preview(scope: FolderScope, path: String, provider: String? = null) {
        val prov = provider ?: _state.value.files?.takeIf { it.scope == scope }?.provider
        _state.update { it.copy(preview = PreviewUi(path)) }
        viewModelScope.launch {
            try {
                val p = source.preview(scope, path, prov)
                _state.update { s -> if (s.preview?.path == path) s.copy(preview = PreviewUi(path, loading = false, preview = p)) else s }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { s -> if (s.preview?.path == path) s.copy(preview = PreviewUi(path, loading = false, error = describe(e))) else s }
            }
        }
    }

    fun closePreview() = _state.update { it.copy(preview = null) }

    // ── index refresh ───────────────────────────────────────────────────────

    fun refreshReindex() {
        val pid = _state.value.files?.scope ?: return
        viewModelScope.launch {
            try {
                val st = source.reindexStatus(pid)
                setReindex(pid, st)
                if (st.running) poll(pid)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // no status (older server): the button stays available
            }
        }
    }

    fun startReindex() {
        val f = _state.value.files ?: return
        if (f.reindexStarting || f.reindex?.running == true) return
        _state.update { s -> s.copy(files = s.files?.copy(reindexStarting = true)) }
        viewModelScope.launch {
            try {
                val st = source.reindex(f.scope)
                setReindex(f.scope, st, starting = false)
                _events.tryEmit(ProjectFoldersEvent.ReindexStarted)
                poll(f.scope)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { s -> s.copy(files = s.files?.copy(reindexStarting = false)) }
                fail(e)
            }
        }
    }

    private fun setReindex(pid: FolderScope, st: ReindexStatus, starting: Boolean? = null) = _state.update { s ->
        val f = s.files
        if (f == null || f.scope != pid) s else s.copy(files = f.copy(reindex = st, reindexStarting = starting ?: f.reindexStarting))
    }

    private fun poll(pid: FolderScope) {
        pollJob?.cancel()
        pollJob = viewModelScope.launch {
            repeat(reindexPollMax) {
                delay(reindexPollMs)
                val st = try {
                    source.reindexStatus(pid)
                } catch (e: CancellationException) {
                    throw e
                } catch (_: Exception) {
                    return@launch
                }
                setReindex(pid, st)
                if (!st.running) return@launch
            }
        }
    }

    // ── save an answer into the project folder ──────────────────────────────

    /** Step 1: the server says where and under which name (dry run); the UI asks to confirm. */
    fun prepareSave(conversationId: String, messageId: String) {
        _state.update { it.copy(save = SaveUi(conversationId, messageId)) }
        viewModelScope.launch {
            try {
                val r = source.saveToProject(conversationId, messageId, SaveToProjectRequest(dryRun = true))
                _state.update { s ->
                    s.save?.takeIf { it.messageId == messageId }?.let { s.copy(save = it.copy(folder = r.folder, filename = r.filename, exists = r.exists, loading = false)) } ?: s
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(save = null) }
                fail(e)
            }
        }
    }

    fun setSaveFilename(name: String) = _state.update { s -> s.save?.let { s.copy(save = it.copy(filename = name)) } ?: s }

    fun cancelSave() = _state.update { it.copy(save = null) }

    /** Step 2: after the user's yes. The server never overwrites ("name (2).md"). */
    fun confirmSave() {
        val sv = _state.value.save ?: return
        if (sv.loading || sv.saving) return
        _state.update { it.copy(save = sv.copy(saving = true, error = null)) }
        viewModelScope.launch {
            try {
                val name = sv.filename.trim().ifEmpty { null }
                val r = source.saveToProject(sv.conversationId, sv.messageId, SaveToProjectRequest(filename = name))
                _state.update { it.copy(save = null) }
                _events.tryEmit(ProjectFoldersEvent.Saved(r.folder.ifEmpty { sv.folder }, r.filename.ifEmpty { sv.filename }, r.link))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { s -> s.save?.let { s.copy(save = it.copy(saving = false, error = describe(e))) } ?: s }
            }
        }
    }
}
