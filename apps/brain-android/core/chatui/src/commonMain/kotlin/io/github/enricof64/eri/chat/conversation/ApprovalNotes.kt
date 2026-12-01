// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.model.ApprovalCard

/**
 * SPEC §393. After an approved MCP tool ran the server stores a note for the model (`kind: "mcp_approval"`: «Done: …»
 * plus the tool's raw result). The outcome card already shows the same facts readably, so the note is hidden when the
 * conversation holds that approval's card or its `approval_outcome` entry; with no card to show, only its first line
 * stays (never the raw result). Pure: used by the list of every Compose chat (Android, iOS).
 */
object ApprovalNotes {
    const val KIND = "mcp_approval"

    /** The messages to draw: [messages] with the notes hidden or cut to their first line. Same list when there is no note. */
    fun visible(messages: List<UiMessage>, cards: List<ApprovalCard>): List<UiMessage> {
        if (messages.none { isNote(it) }) return messages
        val shown = HashSet<String>()
        for (c in cards) shown += c.id
        for (m in messages) shown += m.outcomeApprovalIds
        return messages.mapNotNull { m ->
            when {
                !isNote(m) -> m
                m.approvalId != null && m.approvalId in shown -> null
                else -> m.copy(text = m.text.substringBefore('\n').trim())
            }
        }
    }

    /** Position in the drawn list of the message that sits at [index] of [messages] (a hidden one: where it would have been). */
    fun shiftedIndex(messages: List<UiMessage>, visible: List<UiMessage>, index: Int): Int {
        if (visible.size == messages.size) return index
        val keep = visible.mapTo(HashSet()) { it.id }
        return messages.take(index).count { it.id in keep }
    }

    private fun isNote(m: UiMessage) = m.kind == KIND && m.role == Role.ASSISTANT
}
