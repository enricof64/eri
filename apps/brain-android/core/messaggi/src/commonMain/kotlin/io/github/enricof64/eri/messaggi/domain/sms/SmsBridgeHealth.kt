// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain.sms

import io.github.enricof64.eri.messaggi.domain.ChatMessage

/**
 * Is the bridge actually delivering a conversation's SMS? Matrix sync can be perfectly healthy while
 * the `mautrix-gmessages` login is dead (unpaired): the homeserver answers, no SMS ever arrives, and
 * a reply sent to the Matrix room is silently lost. The signal that needs no extra call: the newest
 * incoming message of the conversation exists only on the phone ([ChatMessage.fromPhone]) and is
 * older than [STALE_MILLIS] — past any bridge latency — so the bridge has not delivered it.
 *
 * A false positive (a duplicate the de-dup key missed, a slow bridge) only flips the default reply
 * channel to native SMS, which still reaches the recipient: harmless.
 */
object SmsBridgeHealth {
    const val STALE_MILLIS = 5 * 60_000L

    /** Whether [messages] (a merged conversation, oldest first) shows the bridge not delivering. */
    fun conversationLooksStale(messages: List<ChatMessage>, nowMillis: Long): Boolean =
        messages.lastOrNull { !it.mine && it.msgtype != "m.notice" }?.let { it.fromPhone && nowMillis - it.timestampMillis >= STALE_MILLIS } == true

    /** The list-level reading of the same signal, from a room's last message (any direction). */
    fun lastMessageLooksStale(last: ChatMessage?, nowMillis: Long): Boolean =
        last != null && last.fromPhone && !last.mine && nowMillis - last.timestampMillis >= STALE_MILLIS
}
