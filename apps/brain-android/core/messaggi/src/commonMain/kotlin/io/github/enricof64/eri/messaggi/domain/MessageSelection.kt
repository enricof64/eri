// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

/** A bridge notice is not a message anybody wrote: it cannot be selected. */
fun canSelectMessage(msg: ChatMessage): Boolean = msg.msgtype != "m.notice"

/** [selected] with [id] added, or removed when it was already in. Keeps insertion order. */
fun toggleSelection(selected: List<String>, id: String): List<String> =
    if (id in selected) selected - id else selected + id

/** The selected messages in the conversation's own (chronological) order, whatever the tap order was. */
fun selectedInOrder(messages: List<ChatMessage>, selected: Collection<String>): List<ChatMessage> =
    messages.filter { it.eventId in selected }

/**
 * The text Copy and Share put out for [selected] (chronological): messages without text are skipped.
 * One text is plain. Several texts are joined by a new line; when they come from more than one person
 * (counting «me» as one) each line starts with «Name, HH:mm: » so the result still reads as a dialogue.
 * `null` when no selected message has text.
 */
fun selectionText(selected: List<ChatMessage>, meLabel: String, formatTime: (Long) -> String): String? {
    val withText = selected.mapNotNull { m -> messageActionText(m)?.let { m to it } }
    if (withText.isEmpty()) return null
    val people = withText.map { (m, _) -> if (m.mine) "\u0000me" else m.sender }.toSet()
    if (withText.size == 1 || people.size == 1) return withText.joinToString("\n") { it.second }
    return withText.joinToString("\n") { (m, text) ->
        val who = if (m.mine) meLabel else m.senderName.ifBlank { m.sender }
        "$who, ${formatTime(m.timestampMillis)}: $text"
    }
}

/**
 * Whether the selection can be deleted: the chat must allow it ([chatAllowsDelete], today WhatsApp
 * rooms, whose bridge turns a Matrix redaction into «delete for everyone») and every selected message
 * must be one of the account's own real events (not a phone-only SMS, not a local pending bubble).
 */
fun selectionCanDelete(selected: List<ChatMessage>, myUserId: String?, chatAllowsDelete: Boolean, localEventIdPrefix: String): Boolean =
    chatAllowsDelete && myUserId != null && selected.isNotEmpty() && selected.all {
        it.sender == myUserId && !it.fromPhone && it.msgtype != "m.notice" && !it.eventId.startsWith(localEventIdPrefix)
    }
