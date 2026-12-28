// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app.push

import io.github.enricof64.eri.mail.ConversationItem
import io.github.enricof64.eri.shared.nav.MailLink

/**
 * The pure parts of the new-mail preview (no Android here, so the JVM tests cover them). The server's push is a wake-up with a count
 * and an opaque mailbox id; the sender, the subject and the first line come from this phone's own request to the server, never from the push.
 */
object MailPreviewLogic {
    /** At most this many conversations get their own notification per wake-up; the rest are in the mailbox summary. */
    const val MAX = 5
    private const val SENDER_MAX = 60
    private const val SUBJECT_MAX = 120
    private const val SNIPPET_MAX = 200

    /** The mailbox the wake-up is about (`brain://mail?mailbox=<id>`), or null (every mailbox, e.g. an older server). */
    fun mailboxOf(deepLink: String?): String? = MailLink.parse(deepLink)?.mailbox

    /** The unread Inbox conversations to show: the newest first, no more than [count] (when known) and no more than [MAX]. */
    fun pick(items: List<ConversationItem>, count: Int?): List<ConversationItem> =
        items.filter { it.isUnread && it.inInbox && it.snoozedUntil == null }
            .sortedByDescending { it.date }
            .take(minOf(count ?: MAX, MAX).coerceAtLeast(1))

    /** What is left once [shown] conversations are listed: «and N more» in the summary. */
    fun more(count: Int?, shown: Int): Int = ((count ?: 0) - shown).coerceAtLeast(0)

    fun sender(item: ConversationItem): String = clip(item.from.display, SENDER_MAX)

    fun subject(item: ConversationItem, fallback: String): String = clip(item.subject, SUBJECT_MAX).ifBlank { fallback }

    /** The first line of the message: one line, clipped. */
    fun snippet(item: ConversationItem): String = clip(item.snippet, SNIPPET_MAX)

    /** One channel per mailbox (Android's own per-mailbox sound and mute); the id never changes once shipped. */
    fun channelId(mailbox: String): String = "new_mail_" + mailbox.map { if (it.isLetterOrDigit() || it == '-' || it == '_') it else '_' }.joinToString("").take(48)

    /** Stable per conversation: a second wake-up updates the notification instead of adding one. Never 0 (the summary id is [summaryId]). */
    fun notificationId(mailbox: String, cid: String): Int = (fnv("$mailbox|$cid") and 0x3fffffff).toInt().coerceAtLeast(1)

    fun summaryId(mailbox: String): Int = (fnv("summary|$mailbox") and 0x3fffffff).toInt().coerceAtLeast(1)

    fun groupKey(mailbox: String): String = "mail:$mailbox"

    private fun clip(s: String, max: Int): String {
        val one = s.replace(Regex("\\s+"), " ").trim()
        return if (one.length <= max) one else one.take(max - 1).trimEnd() + "…"
    }

    private fun fnv(s: String): Long {
        var h = 0xcbf29ce484222325uL
        for (b in s.encodeToByteArray()) { h = (h xor b.toULong()) * 0x100000001b3uL }
        return (h shr 1).toLong()
    }
}
