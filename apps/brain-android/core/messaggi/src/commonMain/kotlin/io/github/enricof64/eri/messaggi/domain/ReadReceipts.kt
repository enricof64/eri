// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.longOrNull

/** Read receipts from `/sync` (`rooms.join.*.ephemeral`, event `m.receipt`), SPEC §683. Only what the
 * homeserver really reports is used: there is no guess about delivery or about who has seen what. */

/** `content` of an `m.receipt` event is `{eventId: {"m.read": {userId: {"ts": n}}}}`. Returns the event each
 * user has read up to; when one user appears under several events the one with the latest `ts` wins. */
internal fun parseReadReceipts(content: JsonObject): Map<String, String> {
    val best = HashMap<String, Pair<String, Long>>()
    for ((eventId, perType) in content) {
        val users = ((perType as? JsonObject)?.get("m.read") as? JsonObject) ?: continue
        for ((userId, info) in users) {
            val ts = ((info as? JsonObject)?.get("ts") as? JsonPrimitive)?.longOrNull ?: 0L
            val cur = best[userId]
            if (cur == null || ts >= cur.second) best[userId] = eventId to ts
        }
    }
    return best.mapValues { it.value.first }
}

/** `content.user_ids` of an `m.typing` event. */
internal fun parseTypingUsers(content: JsonObject): Set<String> =
    (content["user_ids"] as? JsonArray).orEmpty().mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.toSet()

/** The own message the other party has read last: the newest `mine` message at or before the furthest event
 * any of [otherReceipts] points to. [messages] is chronological. Null when no receipt of the other party
 * is known, or it points to an event not in the loaded window (never guessed). */
internal fun lastReadOwnEventId(messages: List<ChatMessage>, otherReceipts: Collection<String>): String? {
    if (otherReceipts.isEmpty()) return null
    val index = messages.withIndex().associate { it.value.eventId to it.index }
    val furthest = otherReceipts.mapNotNull { index[it] }.maxOrNull() ?: return null
    return messages.take(furthest + 1).lastOrNull { it.mine }?.eventId
}
