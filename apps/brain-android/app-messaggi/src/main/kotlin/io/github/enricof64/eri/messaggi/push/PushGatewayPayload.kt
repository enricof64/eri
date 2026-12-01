// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.push

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * What Synapse POSTs to the push gateway for a `format: event_id_only` pusher (Matrix
 * Push Gateway API), and what ntfy's own Matrix-gateway endpoint then relays, byte for byte, to
 * the UnifiedPush distributor endpoint: `{"notification":{"event_id","room_id","counts":
 * {"unread":N},...}}`. Deliberately NOT the brain-assist family's `PushMessage`
 * (`{title, body, deep_link, ...}`, in `:core:model`'s `shared.push`) — Synapse's own payload has
 * neither field, by design: with `format: event_id_only`, no message text and no sender ever
 * leave the homeserver, so a WhatsApp/SMS message of the owner's never sits in ntfy's own cache,
 * which `:core:push`'s `AppPushService`/`PushMessage.parse` would otherwise require.
 *
 * Synapse also sends a *badge-only* push — the same envelope with neither [eventId] nor
 * [roomId] — whenever the unread count changes with no specific event to point at (e.g. the owner
 * reads a message on another client/device). [PushGatewayPayload.parse] drops those: showing
 * "Nuovo messaggio" on every such badge update would be a notification with nothing behind it.
 */
@Serializable
data class PushGatewayNotification(
    @SerialName("event_id") val eventId: String? = null,
    @SerialName("room_id") val roomId: String? = null,
)

@Serializable
private data class PushGatewayEnvelope(val notification: PushGatewayNotification? = null)

/** Pure on purpose (no Android types): unit-tested without a running push service. */
object PushGatewayPayload {
    /** `null` for anything unreadable or a badge-only push (see the class doc) — the caller
     * then does nothing, never shows an empty notification. */
    fun parse(raw: String): PushGatewayNotification? {
        val s = raw.trim()
        if (s.isEmpty()) return null
        val notification = runCatching { BrainJson.decodeFromString(PushGatewayEnvelope.serializer(), s) }
            .getOrNull()?.notification ?: return null
        return notification.takeIf { it.eventId != null && it.roomId != null }
    }
}
