// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

/** A locally-sent native SMS (Obj 2), shown as an overlay bubble before/instead of whatever the
 * `mautrix-gmessages` bridge echoes back (if it ever does — deliberately NOT built/assumed in
 * this round, see the module README's native-SMS section). Never persisted: in-memory only, for
 * the life of the process, exactly like [io.github.enricof64.eri.messaggi.domain.ChatRoom] itself. */
data class PendingSms(
    val localId: String,
    /** [io.github.enricof64.eri.shared.calls.PhoneNumbers.matchKey] of the recipient — how this
     * is matched against a room's [ChatRoom.contactPhoneCandidate] for display, and how a
     * newly-appeared room is recognized as "the one this was sent to" (Obj 2, a brand new
     * number). */
    val matchKey: String,
    val body: String,
    val timestampMillis: Long,
    val state: State,
) {
    enum class State { SENDING, SENT, FAILED }

    /** For display inside a conversation (merged alongside real, bridge-synced
     * [ChatMessage]s) — never a real Matrix event, [ChatMessage.eventId] is just this local id
     * prefixed so it can never collide with one. */
    fun toChatMessage(senderName: String): ChatMessage = ChatMessage(
        eventId = "local-sms-$localId",
        roomId = "",
        sender = "local-sms",
        senderName = senderName,
        body = displayBody(),
        timestampMillis = timestampMillis,
        mine = true,
        msgtype = "m.text",
    )

    private fun displayBody(): String = when (state) {
        State.SENDING -> "$body · in sospeso"
        State.SENT -> "$body · inviato (SMS)"
        State.FAILED -> "$body · invio non riuscito"
    }
}
