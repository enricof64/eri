// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import io.github.enricof64.eri.messaggi.domain.PendingSms
import java.util.UUID
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

/**
 * The local-only overlay of native-SMS bubbles (Obj 2) — keyed by the recipient's
 * [io.github.enricof64.eri.shared.calls.PhoneNumbers.matchKey], never by room id (a brand new
 * number has no room at all yet, see [io.github.enricof64.eri.messaggi.ui.PendingComposeViewModel]).
 * Pure/Android-free on purpose (no coroutines beyond plain [kotlinx.coroutines.flow.MutableStateFlow],
 * no `Context`) so it is directly testable.
 *
 * Deliberately NOT persisted and NOT echoed into Matrix — see the module README's native-SMS
 * section for why an echo is not built this round. In-memory only, for the life of the process,
 * same lifetime as [io.github.enricof64.eri.messaggi.domain.RoomAccumulator]'s own rooms.
 */
class PendingSmsStore {
    private val _byKey = MutableStateFlow<Map<String, List<PendingSms>>>(emptyMap())
    val byKey: StateFlow<Map<String, List<PendingSms>>> = _byKey.asStateFlow()

    /** Returns the new entry's [PendingSms.localId] — the caller passes it back to [updateState]
     * once [io.github.enricof64.eri.messaggi.data.NativeSmsSender] reports an outcome. */
    fun add(matchKey: String, body: String, nowMillis: Long = System.currentTimeMillis()): String {
        val id = UUID.randomUUID().toString()
        val entry = PendingSms(id, matchKey, body, nowMillis, PendingSms.State.SENDING)
        _byKey.update { it + (matchKey to (it[matchKey].orEmpty() + entry)) }
        return id
    }

    fun updateState(matchKey: String, localId: String, state: PendingSms.State) {
        _byKey.update { map ->
            val list = map[matchKey] ?: return@update map
            map + (matchKey to list.map { if (it.localId == localId) it.copy(state = state) else it })
        }
    }

    fun forKey(matchKey: String): List<PendingSms> = _byKey.value[matchKey].orEmpty()
}
