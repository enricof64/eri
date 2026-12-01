// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

/** msgtypes whose [ChatMessage.body] is a filename/placeholder, never text a person wrote. */
private val NON_TEXT_MSGTYPES = setOf("m.image", "m.video", "m.audio", "m.file", "m.location", "m.sticker", "m.notice")

/**
 * The text a long-press «Copia» / «Inoltra» / «Condividi…» acts on, or `null` when the message has
 * none (media-only, location, bridge notice, blank). [ChatMessage.body] is already the plain
 * text the bubble shows: the Matrix reply fallback («> quoted …») is stripped when the event is
 * parsed (see `stripReplyFallback`) and the quoted message itself lives in a separate
 * [ReplyQuote], so neither the quote nor any HTML formatting ever leaks into the copied text.
 */
fun messageActionText(msg: ChatMessage): String? {
    // SPEC §697: copying/forwarding/sharing a captioned media message acts on its caption.
    msg.caption?.takeIf { it.isNotBlank() }?.let { return it }
    if (msg.msgtype in NON_TEXT_MSGTYPES) return null
    return msg.body.takeIf { it.isNotBlank() }
}

/** One row of the long-press menu, in display order. */
enum class MessageMenuEntry { REACT, REPLY, COPY, FORWARD, SHARE, EDIT, SELECT }

/**
 * Which rows the long-press menu shows for [msg]. Copy/Share are available for every message
 * with text (SMS and received ones included, no permission needed); Forward additionally needs
 * [forwardAvailable] (a list of target chats). React/Reply/Edit keep their existing conditions.
 * An empty list means the long press must do nothing (no empty menu).
 */
fun messageMenuEntries(
    msg: ChatMessage,
    canReact: Boolean,
    canReply: Boolean,
    canEdit: Boolean,
    forwardAvailable: Boolean,
    /** «Select» starts the multi-selection (see `MessageSelection.kt`); off by default so a caller that has no selection UI shows no dead row. */
    canSelect: Boolean = false,
): List<MessageMenuEntry> = buildList {
    val hasText = messageActionText(msg) != null
    if (canReact) add(MessageMenuEntry.REACT)
    if (canReply) add(MessageMenuEntry.REPLY)
    if (hasText) add(MessageMenuEntry.COPY)
    if ((hasText || isForwardableMedia(msg)) && forwardAvailable) add(MessageMenuEntry.FORWARD)
    if (hasText) add(MessageMenuEntry.SHARE)
    if (canEdit) add(MessageMenuEntry.EDIT)
    if (canSelect) add(MessageMenuEntry.SELECT)
}

/** Chats offered as forward targets: not archived, newest/pinned order kept, filtered by [query]
 * (case-insensitive substring of the display name). */
fun forwardTargets(rooms: List<ChatRoom>, query: String): List<ChatRoom> {
    val q = query.trim()
    return rooms.filter { !it.archived && (q.isEmpty() || it.displayName.contains(q, ignoreCase = true)) }
}
