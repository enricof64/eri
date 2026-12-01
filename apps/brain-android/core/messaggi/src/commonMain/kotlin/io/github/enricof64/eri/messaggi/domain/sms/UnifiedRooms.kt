// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain.sms

import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomSource

/**
 * ONE conversation per correspondent in the chat list: the bridge's SMS/RCS rooms and the threads
 * read from this phone, joined by [SmsAddress.key]. Pure Kotlin, read-only (nothing is written to
 * Matrix or to the provider).
 *
 * A local thread is attached to a bridge room when, among the SMS/RCS rooms that are NOT groups:
 *  1. `SmsAddress.key(room.contactPhoneCandidate)` equals the thread key; else
 *  2. the room's display name is itself an address (alphanumeric sender id, short code, number)
 *     whose key equals the thread key; else
 *  3. the room's display name equals the contact name the address book gives the thread's address
 *     (case-insensitive) — the case of a bridge room with no phone candidate.
 * With several candidate rooms the most recently active one wins. A thread matching no room becomes
 * a synthetic room (`local-sms:<key>`, [ChatRoom.smsKey] set) that exists only in this view.
 *
 * WhatsApp rooms never take part, and a group room never absorbs a 1:1 SMS thread (the candidate of
 * a group is whichever member comes first: not a reliable address).
 */
object UnifiedRooms {
    fun merge(
        rooms: List<ChatRoom>,
        matrixMessages: Map<String, List<ChatMessage>>,
        local: List<LocalSmsMessage>,
        smsCategory: ChatCategory,
        readUpTo: (key: String) -> Long,
        nameFor: (address: String) -> String?,
        regionCc: String,
        mmsPlaceholder: String,
    ): List<ChatRoom> {
        if (local.isEmpty()) return rooms
        val threads = local.groupBy { it.key }
        val smsRooms = rooms.filter { it.source == RoomSource.SMS_RCS && !isGroup(matrixMessages[it.roomId]) }
        val byKey = HashMap<String, MutableList<ChatRoom>>()
        val byName = HashMap<String, MutableList<ChatRoom>>()
        for (r in smsRooms) {
            val roomKey = SmsAddress.key(r.contactPhoneCandidate, regionCc) ?: SmsAddress.key(r.displayName, regionCc)
            if (roomKey != null) byKey.getOrPut(roomKey) { ArrayList() } += r
            byName.getOrPut(r.displayName.trim().lowercase()) { ArrayList() } += r
        }
        val attached = HashMap<String, ChatRoom>() // room id -> merged room
        val result = ArrayList<ChatRoom>()
        val consumedRoomIds = HashSet<String>()
        for ((key, thread) in threads) {
            val address = thread.last().address
            val room = byKey[key].orEmpty().filter { it.roomId !in consumedRoomIds }.maxByOrNull { it.sortTimestamp }
                ?: nameFor(address)?.trim()?.lowercase()?.let { n -> byName[n].orEmpty().filter { it.roomId !in consumedRoomIds }.maxByOrNull { it.sortTimestamp } }
            val readTs = readUpTo(key)
            if (room != null) {
                consumedRoomIds += room.roomId
                val matrix = matrixMessages[room.roomId].orEmpty()
                val merged = SmsMerge.mergeConversation(room.roomId, matrix, thread, mmsPlaceholder)
                val onlyLocal = merged.filter { it.fromPhone }
                val readById = thread.associate { "local-sms:${it.id}" to it.read }
                val unreadLocal = onlyLocal.count { !it.mine && it.timestampMillis > readTs && readById[it.eventId] == false }
                attached[room.roomId] = room.copy(
                    lastMessage = merged.lastOrNull { it.msgtype != "m.notice" } ?: room.lastMessage,
                    unreadCount = room.unreadCount + unreadLocal,
                    smsKey = key,
                    // A room joined by name has no phone candidate of its own: the thread's address is the one
                    // to reply to, so native SMS keeps working when the bridge is not delivering.
                    contactPhoneCandidate = room.contactPhoneCandidate ?: replyAddress(address, regionCc),
                    searchBodies = thread.takeLast(SEARCH_BODIES).map { it.body },
                )
            } else {
                val msgs = thread.mapNotNull { SmsMerge.toChatMessage(it, localRoomId(key), mmsPlaceholder) }.sortedWith(SmsMerge.MESSAGE_ORDER)
                if (msgs.isEmpty()) continue
                val unread = thread.count { !it.outgoing && !it.read && it.timestampMillis > readTs }
                result += ChatRoom(
                    roomId = localRoomId(key),
                    displayName = nameFor(address)?.takeIf { it.isNotBlank() } ?: address,
                    source = RoomSource.SMS_RCS,
                    lastMessage = msgs.last(),
                    unreadCount = unread,
                    categories = setOf(smsCategory),
                    contactPhoneCandidate = replyAddress(address, regionCc),
                    smsKey = key,
                    searchBodies = thread.takeLast(SEARCH_BODIES).map { it.body },
                )
            }
        }
        val all = rooms.map { attached[it.roomId] ?: it } + result
        return all.sortedWith(compareByDescending<ChatRoom> { it.pinned }.thenByDescending { it.sortTimestamp })
    }

    private const val SEARCH_BODIES = 200

    /** What a native reply is sent to: the E.164 number, or the exact short code; `null` for an alphanumeric sender. */
    private fun replyAddress(address: String, regionCc: String): String? =
        SmsAddress.toE164(address, regionCc) ?: address.takeIf { SmsAddress.kind(it, regionCc) == SmsAddress.Kind.SHORT_CODE }

    /** More than one distinct non-own sender: a group (the same reading the conversation screen uses). */
    private fun isGroup(messages: List<ChatMessage>?): Boolean =
        messages != null && messages.filter { !it.mine && it.msgtype != "m.notice" }.map { it.sender }.distinct().size > 1
}
