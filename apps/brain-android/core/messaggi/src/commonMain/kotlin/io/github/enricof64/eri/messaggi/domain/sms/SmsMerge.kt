// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain.sms

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import kotlin.math.abs

/**
 * READ-ONLY merge, in the app's own view layer, of one conversation's Matrix messages (from the
 * `mautrix-gmessages` bridge) with the SMS read from this phone. Nothing is ever written back into
 * Matrix. Pure Kotlin.
 *
 * DE-DUPLICATION KEY: (conversation key, direction, normalised body, timestamp within
 * [WINDOW_MILLIS]). The conversation key is the thing both sides were grouped under before this
 * function runs; the rest is decided here:
 *  - direction: `ChatMessage.mine` against `LocalSmsMessage.outgoing`;
 *  - body: [SmsAddress.normalizeBody] on both (Unicode NFC, whitespace collapsed). A local MMS with
 *    no text (or any media) also matches a bridge media event (`m.image`/`m.video`/`m.audio`/
 *    `m.file`) of the same direction in the window;
 *  - time: the Matrix `origin_server_ts` against the provider `date` and, for an incoming SMS, also
 *    `date_sent` — whichever is closer.
 * Matching is ONE-TO-ONE and greedy on the smallest time difference, so two identical messages a few
 * seconds apart ("ok", "ok") in both sources pair up as two, never collapse into one. The Matrix
 * event always wins (it carries reactions, media, replies); the local row only survives when no
 * Matrix event matches ("from this phone").
 *
 * KNOWN WEAK CASES (deliberately conservative: showing a message twice is better than hiding a
 * different one): a body the bridge rewrites (RCS-to-SMS fallback text, an MMS subject line added or
 * dropped) does not match and shows both; an edited RCS message differs from the SMS original; a
 * backfill that stamps old messages with the import time instead of the original time falls outside
 * the window.
 */
object SmsMerge {
    const val WINDOW_MILLIS = 120_000L

    /** Appended to a local outgoing row the provider marks failed (same wording as the pending bubble). */
    const val FAILED_SUFFIX = " · invio non riuscito"

    /**
     * Whether a native SMS sent from this app (shown as a local «pending» bubble) already has its
     * row in [rows] — a matching outgoing message not older than the send. A failed provider row
     * counts too (it then shows its own failure marker, see [FAILED_SUFFIX]), so the bubble is
     * never kept next to a duplicate and a failure is never hidden behind a «sent» one.
     */
    fun pendingIsCovered(pendingBody: String, pendingTimestampMillis: Long, rows: List<ChatMessage>, windowMillis: Long): Boolean =
        rows.any { r ->
            r.mine && r.timestampMillis >= pendingTimestampMillis && r.timestampMillis - pendingTimestampMillis < windowMillis &&
                (r.body == pendingBody || r.body == pendingBody + FAILED_SUFFIX)
        }

    private val MEDIA_TYPES = setOf("m.image", "m.video", "m.audio", "m.file")

    /** The Matrix timeline plus this phone's local-only SMS, oldest first. */
    fun mergeConversation(
        roomId: String,
        matrix: List<ChatMessage>,
        local: List<LocalSmsMessage>,
        mmsPlaceholder: String,
    ): List<ChatMessage> {
        if (local.isEmpty()) return matrix
        val candidates = matrix.withIndex().filter { it.value.msgtype != "m.notice" }.sortedBy { it.value.timestampMillis }
        val times = LongArray(candidates.size) { candidates[it].value.timestampMillis }
        class Pair(val delta: Long, val matrixIndex: Int, val localIndex: Int)
        val pairs = ArrayList<Pair>()
        local.forEachIndexed { li, l ->
            val body = SmsAddress.normalizeBody(l.body)
            val sent = l.sentTimestampMillis ?: l.timestampMillis
            var i = lowerBound(times, minOf(l.timestampMillis, sent) - WINDOW_MILLIS)
            while (i < candidates.size && times[i] <= maxOf(l.timestampMillis, sent) + WINDOW_MILLIS) {
                val m = candidates[i].value
                if (m.mine == l.outgoing && sameContent(m, body)) {
                    val d = minOf(abs(m.timestampMillis - l.timestampMillis), abs(m.timestampMillis - sent))
                    if (d <= WINDOW_MILLIS) pairs += Pair(d, candidates[i].index, li)
                }
                i++
            }
        }
        pairs.sortWith(compareBy<Pair>({ it.delta }, { it.matrixIndex }, { it.localIndex }))
        val usedMatrix = HashSet<Int>()
        val usedLocal = HashSet<Int>()
        for (p in pairs) {
            if (p.matrixIndex in usedMatrix || p.localIndex in usedLocal) continue
            usedMatrix += p.matrixIndex
            usedLocal += p.localIndex
        }
        val localOnly = local.withIndex().filter { it.index !in usedLocal }.mapNotNull { (_, l) -> toChatMessage(l, roomId, mmsPlaceholder) }
        if (localOnly.isEmpty()) return matrix
        return (matrix + localOnly).sortedWith(MESSAGE_ORDER)
    }

    /** Local-only messages of [local] after matching against [matrix]: what the conversation view adds. */
    fun localOnly(roomId: String, matrix: List<ChatMessage>, local: List<LocalSmsMessage>, mmsPlaceholder: String): List<ChatMessage> =
        mergeConversation(roomId, matrix, local, mmsPlaceholder).filter { it.fromPhone }

    /** Orders by time; at the same millisecond the Matrix event comes first, then by id: stable. */
    val MESSAGE_ORDER: Comparator<ChatMessage> =
        compareBy<ChatMessage>({ it.timestampMillis }, { if (it.fromPhone) 1 else 0 }, { it.eventId })

    /** A local row with no text can only be the bridge's media event; otherwise the bodies must match. */
    private fun sameContent(m: ChatMessage, normalizedLocalBody: String): Boolean =
        if (normalizedLocalBody.isEmpty()) m.msgtype in MEDIA_TYPES else SmsAddress.normalizeBody(m.body) == normalizedLocalBody

    private fun lowerBound(times: LongArray, value: Long): Int {
        var lo = 0
        var hi = times.size
        while (lo < hi) {
            val mid = (lo + hi) ushr 1
            if (times[mid] < value) lo = mid + 1 else hi = mid
        }
        return lo
    }

    /** A local-only message as a [ChatMessage] ([ChatMessage.fromPhone] = true); `null` for an empty one. */
    fun toChatMessage(l: LocalSmsMessage, roomId: String, mmsPlaceholder: String): ChatMessage? {
        val text = l.body.ifBlank { if (l.hasMedia || l.isMms) mmsPlaceholder else return null }
        val body = if (l.failed && l.outgoing) text + FAILED_SUFFIX else text
        return ChatMessage(
            eventId = "local-sms:${l.id}", roomId = roomId, sender = "local-phone:" + (if (l.outgoing) "me" else l.key),
            senderName = l.address, body = body, timestampMillis = l.timestampMillis, mine = l.outgoing, fromPhone = true,
        )
    }
}
