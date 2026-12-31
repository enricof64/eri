// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.mail.MailText
import io.github.enricof64.eri.mail.ThreadMessage

/** What the thread header says about the people in a conversation, derived from its messages (pure, so it is testable). */
internal object ThreadHeader {
    /** The distinct senders in order of first appearance, by address (the display name when there is none); blanks dropped. */
    fun senders(messages: List<ThreadMessage>): List<String> {
        val seen = LinkedHashMap<String, String>()
        messages.forEach { m ->
            val key = m.from.addr.ifBlank { m.from.display }.trim().lowercase()
            if (key.isNotEmpty() && key !in seen) seen[key] = MailText.clean(m.from.display).ifBlank { m.from.addr }
        }
        return seen.values.toList()
    }
}
