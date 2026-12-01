// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import kotlin.uuid.ExperimentalUuidApi
import kotlin.uuid.Uuid

@OptIn(ExperimentalUuidApi::class)
internal fun newTurnUuid(): String = Uuid.random().toString()

/** Access-ordered map with a cap (java's LinkedHashMap(accessOrder) is not in common Kotlin): a read or a write makes the key the newest. */
internal class SnapshotLru(private val max: Int) {
    private val map = LinkedHashMap<String, ConversationState>()
    operator fun get(key: String): ConversationState? = map.remove(key)?.also { map[key] = it }
    operator fun set(key: String, value: ConversationState) {
        map.remove(key)
        map[key] = value
        while (map.size > max) map.remove(map.keys.first())
    }
}
