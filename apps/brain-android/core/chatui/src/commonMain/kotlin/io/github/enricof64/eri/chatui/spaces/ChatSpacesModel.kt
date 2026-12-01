// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.spaces

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.shared.spaces.Space
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * The work spaces of the person as the chat list shows them (SPEC §404): the list's space chips and the choice made on
 * them. There is no switcher: this is only a filter over the one list, and the space of a request stays the open chat's.
 */
class ChatSpacesModel(val backend: ChatSpacesBackend, private val scope: CoroutineScope) {
    private val _workSpaces = MutableStateFlow(backend.workSpaces())

    /** The person's work spaces (empty = ERI Chat is exactly as without spaces). */
    val workSpaces: StateFlow<List<Space>> = _workSpaces.asStateFlow()

    val hasWork: Boolean get() = _workSpaces.value.isNotEmpty()

    private val _selected = MutableStateFlow<String?>(null)

    /** The space chip chosen on the list: null = every space, [ChatSpaceRules.PERSONAL], or a work space id. */
    val selected: StateFlow<String?> = _selected.asStateFlow()

    fun select(id: String?) { _selected.value = id }

    fun nameOf(spaceId: String?): String? = spaceId?.let { id -> _workSpaces.value.firstOrNull { it.id == id }?.name }

    /** DEBUG SEAM (`-eriDevWorkDialog`): the work-chat sheet opens at start on this step. */
    var devStart: StartDialog? by mutableStateOf<StartDialog?>(null)

    private var lastAsked = 0L

    /**
     * Asks the server for the spaces, at most once a minute, off the list's path; [onChanged] runs when the set of work
     * spaces differs from before (the list is then read again). Never while the server is known to be unreachable.
     */
    fun refreshInBackground(reachable: Boolean, now: Long, onChanged: () -> Unit) {
        if (!reachable || now - lastAsked < REFRESH_EVERY_MS) return
        lastAsked = now
        scope.launch {
            val before = _workSpaces.value.map { it.id }
            if (!backend.refresh()) return@launch
            _workSpaces.value = backend.workSpaces()
            if (before != _workSpaces.value.map { it.id }) {
                if (_selected.value != null && _selected.value != ChatSpaceRules.PERSONAL && _workSpaces.value.none { it.id == _selected.value }) _selected.value = null
                onChanged()
            }
        }
    }

    private companion object { const val REFRESH_EVERY_MS = 60_000L }
}
