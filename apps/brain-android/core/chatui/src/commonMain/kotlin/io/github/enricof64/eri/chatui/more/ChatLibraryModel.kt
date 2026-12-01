// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.more

import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.shared.history.ConversationPatch
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.TrashedConversation
import io.github.enricof64.eri.shared.net.ChatErrorWhat
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class ArchivedState(
    val items: List<HistoryConversation> = emptyList(),
    val loaded: Boolean = false,
    val error: String? = null,
    /** An «Unarchive» that failed. */
    val actionError: String? = null,
)

data class TrashState(
    val items: List<TrashedConversation> = emptyList(),
    val retentionDays: Int = 30,
    val loaded: Boolean = false,
    val error: String? = null,
    /** A restore / delete that failed. */
    val actionError: String? = null,
)

/**
 * The archive and the trash of ERI Chat (SPEC §74): the places a chat can be put back from, so an archive or a delete
 * by mistake is not the end of it. [onListChanged] reloads the main list after a chat came back.
 */
class ChatLibraryModel(
    private val backend: ChatBackend,
    private val scope: CoroutineScope,
    private val say: (Throwable, ChatErrorWhat) -> String,
    private val onListChanged: () -> Unit,
) {
    private val _archived = MutableStateFlow(ArchivedState())
    val archived: StateFlow<ArchivedState> = _archived.asStateFlow()
    private val _trash = MutableStateFlow(TrashState())
    val trash: StateFlow<TrashState> = _trash.asStateFlow()

    fun loadArchived(actionError: String? = null) {
        _archived.update { it.copy(error = null) }
        scope.launch {
            try {
                val items = backend.archivedConversations()
                _archived.update { ArchivedState(items = items, loaded = true, actionError = actionError) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _archived.update { it.copy(loaded = true, error = say(e, ChatErrorWhat.LOAD), actionError = actionError) }
            }
        }
    }

    /** The chat goes back to the main list. */
    fun unarchive(cv: HistoryConversation) {
        _archived.update { it.copy(items = it.items.filterNot { c -> c.id == cv.id }, actionError = null) }
        scope.launch {
            try {
                backend.patch(cv.id, ConversationPatch(archived = false))
                onListChanged()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val msg = say(e, ChatErrorWhat.SAVE)
                loadArchived(msg)
            }
        }
    }

    fun loadTrash(actionError: String? = null) {
        _trash.update { it.copy(error = null) }
        scope.launch {
            try {
                val page = backend.trash()
                _trash.update { TrashState(items = page.results, retentionDays = page.retentionDays, loaded = true, actionError = actionError) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _trash.update { it.copy(loaded = true, error = say(e, ChatErrorWhat.LOAD), actionError = actionError) }
            }
        }
    }

    fun restore(item: TrashedConversation) = trashAction(item.id, restored = true) { backend.restoreFromTrash(item.id) }

    fun purge(item: TrashedConversation) = trashAction(item.id) { backend.purgeFromTrash(item.id) }

    fun emptyTrash() = trashAction(null) { backend.emptyTrash() }

    /** [id] null = every item. The row leaves at once; a failure reloads the trash as the server has it, with the reason. */
    private fun trashAction(id: String?, restored: Boolean = false, call: suspend () -> Unit) {
        _trash.update { it.copy(items = if (id == null) emptyList() else it.items.filterNot { t -> t.id == id }, actionError = null) }
        scope.launch {
            try {
                call()
                if (restored) onListChanged()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val msg = say(e, ChatErrorWhat.SAVE)
                loadTrash(msg)
            }
        }
    }
}
