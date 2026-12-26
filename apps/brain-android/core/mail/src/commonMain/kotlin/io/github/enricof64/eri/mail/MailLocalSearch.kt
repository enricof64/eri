// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

/**
 * Search over what this phone holds, for when the server cannot be reached. The disk has no plain text, so the cache is decrypted and
 * scanned in memory (it is bounded by [CacheSize]). Understands the operators a phone person types: `from:`, `is:unread`, `is:starred`,
 * `has:attachment`; every other word must appear in the subject, snippet, sender, participants or an opened body (case-insensitive).
 */
object MailLocalSearch {
    fun run(rows: List<Pair<ConversationItem, String>>, q: String, accounts: List<String>, limit: Int = 50): List<ConversationItem> {
        val words = ArrayList<String>(); val from = ArrayList<String>()
        var unread = false; var starred = false; var att = false
        for (t in q.trim().lowercase().split(Regex("\\s+")).filter { it.isNotEmpty() }.take(30)) when {
            t == "is:unread" -> unread = true
            t == "is:starred" || t == "is:flagged" -> starred = true
            t == "has:attachment" -> att = true
            t.startsWith("from:") && t.length > 5 -> from += t.removePrefix("from:")
            else -> words += t
        }
        return rows.asSequence()
            .filter { (c, _) -> accounts.isEmpty() || c.mailbox.id in accounts }
            .filter { (c, _) -> (!unread || c.isUnread) && (!starred || c.starred) && (!att || c.hasAtt) }
            .filter { (c, _) -> from.all { f -> c.from.addr.lowercase().contains(f) || c.from.name.lowercase().contains(f) } }
            .filter { (c, body) ->
                val hay = (c.subject + "\n" + c.snippet + "\n" + c.from.name + " " + c.from.addr + "\n" + c.participants.joinToString(" ") + "\n" + body).lowercase()
                words.all { it in hay }
            }
            .map { it.first }
            .sortedByDescending { MailDates.epochMs(it.date) ?: 0L }
            .take(limit).toList()
    }
}
