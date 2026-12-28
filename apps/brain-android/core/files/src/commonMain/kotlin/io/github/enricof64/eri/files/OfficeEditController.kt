// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/** Where an editing screen is. */
sealed interface EditState {
    data object Opening : EditState

    /**
     * The editor can be shown: [load] is what the first session gives (it never changes while the screen is open). Every renewed token
     * arrives as [renewed] (with [renewCount] going up by one each time); [renewFailing] is true while a renewal has failed and is being retried.
     */
    class Ready(val load: EditorLoad, val renewed: EditSession?, val renewCount: Int, val renewFailing: Boolean) : EditState
    class Failed(val problem: OfficeEditing.Problem, val error: FilesError) : EditState
}

/**
 * One open editor: mints the session, then keeps the token alive by asking for a new session [OfficeEditing.renewDelayMs] after each one.
 * The scope is the screen's: leaving the screen ends the loop. [pause] and [nowMs] are the clock (tests give a fake one).
 * Nothing here logs a token or an editor address.
 */
class OfficeEditController(
    private val backend: FilesBackend,
    private val space: String,
    private val itemId: String,
    private val mode: EditMode,
    private val scope: CoroutineScope,
    private val nowMs: () -> Long,
    private val pause: suspend (Long) -> Unit = { delay(it) },
) {
    private val _state = MutableStateFlow<EditState>(EditState.Opening)
    val state: StateFlow<EditState> = _state
    private var job: Job? = null
    private var before: FileItem? = null
    private var count = 0

    /** Opens the first session and starts the renewal loop. Safe to call again after a failure (a retry). */
    fun start() {
        job?.cancel()
        _state.value = EditState.Opening
        job = scope.launch {
            before = runCatching { backend.item(space, itemId) }.getOrNull()
            val first = try { backend.editSession(space, itemId, mode) } catch (e: CancellationException) { throw e } catch (e: FilesError) {
                _state.value = EditState.Failed(OfficeEditing.problemOf(e), e); return@launch
            }
            val load = OfficeEditing.loadFor(first)
            if (load == null) {
                _state.value = EditState.Failed(OfficeEditing.Problem.UNAVAILABLE, FilesError.Decode("no editor address")); return@launch
            }
            _state.value = EditState.Ready(load, null, 0, false)
            var current = first
            var mintedAt = nowMs()
            while (isActive) {
                pause(OfficeEditing.renewDelayMs(current.expiresAt, mintedAt))
                var next: EditSession? = null
                while (next == null && isActive) {
                    try {
                        next = backend.editSession(space, itemId, mode)
                    } catch (e: CancellationException) { throw e } catch (e: FilesError) {
                        val p = OfficeEditing.problemOf(e)
                        // access taken away or the file gone: nothing to retry; anything else is tried again (a network gap, a busy editor)
                        if (p == OfficeEditing.Problem.NOT_ALLOWED || p == OfficeEditing.Problem.NOT_FOUND) { _state.value = EditState.Failed(p, e); return@launch }
                        val s = _state.value
                        if (s is EditState.Ready) _state.value = EditState.Ready(s.load, s.renewed, s.renewCount, true)
                        pause(OfficeEditing.RETRY_MS)
                    }
                }
                if (next == null) return@launch
                current = next; mintedAt = nowMs(); count++
                _state.value = EditState.Ready(load, next, count, false)
            }
        }
    }

    /** Stops the renewal. Call when the screen closes. */
    fun stop() { job?.cancel(); job = null }

    /**
     * After the editor closed: asks the server for the item again and says whether it holds a new revision (the editor saved).
     * Null when the answer could not be had (offline): the folder is refreshed anyway, but no claim is made.
     */
    suspend fun savedSinceOpening(): Boolean? {
        val b = before ?: return null
        val now = try { backend.item(space, itemId) } catch (e: CancellationException) { throw e } catch (e: FilesError) { return null }
        return OfficeEditing.saved(b, now)
    }
}
