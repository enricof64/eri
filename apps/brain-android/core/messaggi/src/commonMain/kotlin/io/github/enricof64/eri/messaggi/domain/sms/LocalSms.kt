// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain.sms

/**
 * One SMS (or the text of one MMS) read from this phone's Telephony provider. In-memory only: it
 * is never written to disk by this app, never sent to a server and never logged (see
 * [io.github.enricof64.eri.messaggi.data.sms.LocalSmsRepository]).
 *
 * [id] is `sms:<_id>` / `mms:<_id>`, stable across refreshes. [key] is [SmsAddress.key] of
 * [address]: the conversation key shared with the Matrix SMS rooms.
 */
data class LocalSmsMessage(
    val id: String,
    val threadId: Long,
    val address: String,
    val key: String,
    val body: String,
    /** Provider `date`, milliseconds (an MMS `date` is in seconds: the reader converts it). */
    val timestampMillis: Long,
    /** Provider `date_sent` (when the sender's network stamped it), milliseconds; incoming only. */
    val sentTimestampMillis: Long? = null,
    val outgoing: Boolean,
    /** The provider's own `read` flag (Google Messages flips it when the thread is read there). */
    val read: Boolean = true,
    /** The SIM the provider recorded for this message: replies on this thread prefer it. */
    val subscriptionId: Int? = null,
    val isMms: Boolean = false,
    /** An MMS carrying something other than text (image, video, audio...): only the bridge can show it. */
    val hasMedia: Boolean = false,
    val failed: Boolean = false,
)

/** Prefix of the synthetic room id of a conversation that exists only on this phone. */
const val LOCAL_ROOM_PREFIX = "local-sms:"

fun localRoomId(key: String): String = LOCAL_ROOM_PREFIX + key

fun isLocalRoomId(roomId: String): Boolean = roomId.startsWith(LOCAL_ROOM_PREFIX)

/** The conversation key inside a synthetic room id, or `null` for a real Matrix room id. */
fun localRoomKey(roomId: String): String? = if (isLocalRoomId(roomId)) roomId.removePrefix(LOCAL_ROOM_PREFIX) else null
