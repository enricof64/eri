// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.composer

import io.github.enricof64.eri.shared.history.FolderListing
import io.github.enricof64.eri.shared.history.FolderPicker
import io.github.enricof64.eri.shared.history.FolderPickerState
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/**
 * «Link folder» of the «+» menu: the picker of the folders a chat works with (SPEC §21.11), the same pure state machine
 * ([FolderPicker]) Android's chat uses, driven here with a plain coroutine scope so it runs on iOS too.
 * [load] is `GET /v1/history/folders`; [onDone] gets the chosen folders when the person taps «Done».
 */
class FolderLink(
    private val scope: CoroutineScope,
    private val load: suspend (owner: String?, path: String?, query: String?, provider: String?) -> FolderListing,
    private val describe: (Throwable) -> String,
    private val onDone: (List<KnowledgeFolder>) -> Unit,
    private val searchDebounceMs: Long = 300,
) {
    private val _state = MutableStateFlow<FolderPickerState?>(null)
    /** The open picker, or null. */
    val state: StateFlow<FolderPickerState?> = _state.asStateFlow()
    private var job: Job? = null

    fun open(owner: String?, selected: List<KnowledgeFolder>) {
        _state.value = FolderPicker.start(owner, selected)
        reload(debounce = false)
    }

    fun browse(path: String) { update { FolderPicker.browse(it, path) }; reload(false) }
    fun up() { update { FolderPicker.up(it) }; reload(false) }
    fun provider(id: String) { update { FolderPicker.switchProvider(it, id) }; reload(false) }
    fun choose(path: String? = null) = update { s -> if (path == null) FolderPicker.choose(s) else FolderPicker.choose(s, path) }
    fun remove(folder: KnowledgeFolder) = update { FolderPicker.remove(it, folder) }

    fun search(query: String) {
        if (query.isBlank()) { browse(_state.value?.path ?: "/"); return }
        update { FolderPicker.search(it, query) }
        reload(debounce = true)
    }

    /** «Done»: closes the picker and hands the chosen folders over. */
    fun done() {
        val chosen = _state.value?.selected ?: return
        close()
        onDone(chosen)
    }

    fun close() { job?.cancel(); _state.value = null }

    private fun update(f: (FolderPickerState) -> FolderPickerState) = _state.update { s -> s?.let(f) }

    private fun reload(debounce: Boolean) {
        val p = _state.value ?: return
        if (!p.loading) return
        val path = p.path
        val query = p.query.trim()
        job?.cancel()
        job = scope.launch {
            if (debounce) delay(searchDebounceMs)
            try {
                val l = load(p.owner, path, query.ifEmpty { null }, p.provider.takeIf { it != KnowledgeFolder.PROVIDER_NEXTCLOUD })
                update { FolderPicker.loaded(it, path, query, l) }
                // the source asked for is not available here (e.g. no Nextcloud): the first one that is, until the person picks one
                _state.value?.let { cur ->
                    FolderPicker.autoProvider(cur)?.let { next ->
                        update { FolderPicker.switchProvider(it, next, auto = true) }
                        reload(false)
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                update { FolderPicker.failed(it, path, query, describe(e)) }
            }
        }
    }
}
