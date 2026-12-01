// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

/** What a reply points at: the original event and its sender's MXID (added to `m.mentions`). */
data class ReplyTarget(val eventId: String, val senderId: String)

/** The quote a bubble / the composer chip shows for a reply. */
sealed interface ReplyQuote {
    /** Original is loaded: [message] gives sender name, body and msgtype. */
    data class Found(val message: ChatMessage) : ReplyQuote

    /** Original not in the loaded timeline (older than the backfill, or redacted): the UI shows
     * a placeholder and the quote is not tappable. */
    data class Unavailable(val eventId: String) : ReplyQuote
}

/** Looks [replyToEventId] up in [messages]; a missing original is [ReplyQuote.Unavailable],
 * never an exception. */
fun resolveReplyQuote(messages: List<ChatMessage>, replyToEventId: String): ReplyQuote =
    messages.firstOrNull { it.eventId == replyToEventId }?.let { ReplyQuote.Found(it) }
        ?: ReplyQuote.Unavailable(replyToEventId)

/** Whether a message can be replied to: the room must allow posting, and the message must be a
 * real bridged/Matrix event (not a bridge notice, not a local-only native-SMS overlay bubble,
 * which has no event id on the homeserver). */
fun canReplyTo(message: ChatMessage, roomCanReply: Boolean, localEventIdPrefix: String): Boolean =
    roomCanReply && !message.fromPhone && message.msgtype != "m.notice" && !message.eventId.startsWith(localEventIdPrefix)

/** Swipe-to-reply geometry, pure so it is unit-testable. The finger travels [rawPx]; the bubble
 * follows with resistance (80% up to the threshold, 20% beyond, capped at 1.4x threshold). */
fun swipeReplyOffset(rawPx: Float, thresholdPx: Float): Float {
    if (rawPx <= 0f) return 0f
    val shown = if (rawPx <= thresholdPx) rawPx * 0.8f else thresholdPx * 0.8f + (rawPx - thresholdPx) * 0.2f
    return minOf(shown, thresholdPx * 1.4f)
}

/** True once the finger has travelled at least [thresholdPx] (64 dp in the UI). */
fun swipeReplyTriggered(rawPx: Float, thresholdPx: Float): Boolean = rawPx >= thresholdPx
