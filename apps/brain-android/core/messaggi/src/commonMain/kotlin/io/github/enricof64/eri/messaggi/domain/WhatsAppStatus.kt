// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

import io.github.enricof64.eri.messaggi.data.obj
import io.github.enricof64.eri.messaggi.data.str
import kotlinx.serialization.json.JsonObject

/**
 * Recognises the room mautrix-whatsapp creates for WhatsApp *Status* (the contacts' stories): one
 * "WhatsApp Status Broadcast" room per login. The owner does not want them in the chat list nor as
 * notifications, so both gates ask this one object.
 *
 * Two independent signals, either is enough (the name is user-editable and localisable, the
 * portal id is not): the room name, and the bridge portal id `status@broadcast`, which the bridge
 * puts in its `m.bridge`/`uk.half-shot.bridge` state event as `channel.id` (and inside the state
 * key, `fi.mau.whatsapp://whatsapp/status@broadcast...`).
 */
object WhatsAppStatus {
    const val PORTAL_ID = "status@broadcast"
    const val ROOM_NAME = "WhatsApp Status Broadcast"

    fun isStatusName(name: String?): Boolean = name?.trim()?.equals(ROOM_NAME, ignoreCase = true) == true

    fun isStatusPortalId(channelId: String?): Boolean =
        channelId?.trim()?.startsWith(PORTAL_ID, ignoreCase = true) == true

    /** True for an `m.bridge`-type state event that describes the status portal. */
    fun isStatusBridgeEvent(stateKey: String?, content: JsonObject): Boolean =
        isStatusPortalId(content.obj("channel")?.str("id")) ||
            stateKey?.contains(PORTAL_ID, ignoreCase = true) == true
}
