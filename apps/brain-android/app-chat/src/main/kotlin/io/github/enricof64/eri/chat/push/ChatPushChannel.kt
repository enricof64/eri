// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.push

import io.github.enricof64.eri.shared.push.ChannelImportance

/**
 * ERI Chat's own notification channels (SPEC §4.A.3: the server sends chat
 * answers, ERI Code and chat-originated approvals to this app).
 *
 * Ids are versioned like Second Brain's: Android never lets an app raise the
 * importance of an existing channel, so a louder default needs a new id.
 */
enum class ChatPushChannel(val id: String, val importance: ChannelImportance) {
    /** «ERI ha risposto», finished Code sessions: something the user is waiting for. */
    ANSWERS("chat_answers_v1", ChannelImportance.HIGH),
    /** Approve / Deny requests and their outcome. */
    APPROVALS("chat_approvals_v1", ChannelImportance.HIGH),
    /** Everything else that may land here. */
    OTHER("chat_other_v1", ChannelImportance.DEFAULT);

    companion object {
        /** The channel of a server message (pure: unit-tested). */
        fun forMessage(type: String, priorityHint: String?, deepLink: String?): ChatPushChannel {
            val t = type.lowercase()
            if (t == "approval" || t == "approval_result") return APPROVALS
            if (priorityHint?.lowercase() in setOf("warning", "critical")) return ANSWERS
            if (t == "assist" || t == "confirm") return ANSWERS
            val link = deepLink.orEmpty()
            if (link.startsWith("brain://chat/") || link.startsWith("brain://code/")) return ANSWERS
            return OTHER
        }
    }
}
