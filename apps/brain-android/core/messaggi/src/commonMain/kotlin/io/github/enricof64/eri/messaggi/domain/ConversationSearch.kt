// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

/** Search in a conversation never pages back further than this many loaded messages. */
const val MAX_SEARCH_MESSAGES = 2000

/** msgtypes whose [ChatMessage.body] is a filename/placeholder, not text anyone wrote (a file is the exception: its name is searchable). */
private val NO_SEARCH_TEXT = setOf("m.image", "m.video", "m.audio", "m.location", "m.sticker", "m.notice")

/**
 * Lower-cases and strips accents one char at a time, so the folded string has EXACTLY the same
 * length as [s] and a match range in one is the same range in the other (highlighting relies on it).
 */
fun foldForSearch(s: String): String {
    val sb = StringBuilder(s.length)
    for (ch in s) {
        val d = unicodeNfd(ch.toString())
        sb.append((d.firstOrNull() ?: ch).lowercaseChar())
    }
    return sb.toString()
}

/** The text a conversation search looks into for [msg], or `null` when it has none. */
fun searchableText(msg: ChatMessage): String? {
    // SPEC §697: a caption is text somebody wrote; a file's name is searchable next to it.
    msg.caption?.takeIf { it.isNotBlank() }?.let { cap ->
        return if (msg.msgtype == "m.file") listOfNotNull(msg.mediaFilename?.takeIf { it.isNotBlank() }, cap).joinToString("\n") else cap
    }
    if (msg.msgtype in NO_SEARCH_TEXT) return null
    val text = if (msg.msgtype == "m.file") msg.mediaFilename?.takeIf { it.isNotBlank() } ?: msg.body else msg.body
    return text.takeIf { it.isNotBlank() }
}

/** Every non-overlapping occurrence of [query] in [text], case- and accent-insensitive. */
fun searchMatchRanges(text: String, query: String): List<IntRange> {
    val q = foldForSearch(query.trim())
    if (q.isEmpty()) return emptyList()
    val folded = foldForSearch(text)
    val out = ArrayList<IntRange>()
    var from = 0
    while (true) {
        val at = folded.indexOf(q, from)
        if (at < 0) break
        out += at until at + q.length
        from = at + q.length
    }
    return out
}

/** The type filter of an in-conversation search (SPEC §686). Only filters that can be answered from text:
 * photos and voice notes carry no searchable text (see [NO_SEARCH_TEXT]), so there is no «Foto»/«Vocali» scope. */
enum class SearchScope { ALL, LINKS, MINE, OTHERS }

fun matchesSearchScope(msg: ChatMessage, scope: SearchScope): Boolean = when (scope) {
    SearchScope.ALL -> true
    SearchScope.LINKS -> firstPreviewUrl(msg.body) != null
    SearchScope.MINE -> msg.mine
    SearchScope.OTHERS -> !msg.mine
}

/** Event ids of the messages containing [query] (and fitting [scope]), in the same (chronological) order as [messages]. */
fun findSearchMatches(messages: List<ChatMessage>, query: String, scope: SearchScope = SearchScope.ALL): List<String> {
    val q = foldForSearch(query.trim())
    if (q.isEmpty()) return emptyList()
    return messages.mapNotNull { m ->
        m.takeIf { matchesSearchScope(it, scope) && searchableText(it)?.let { t -> foldForSearch(t).contains(q) } == true }?.eventId
    }
}

/**
 * The match to jump to from [current]: [towardsNewer] true = the next newer one, false = the
 * previous (older) one; wraps around. `null` [current] (or one no longer in [matches]) starts at the
 * newest match, like a chat app does.
 */
fun stepSearchMatch(matches: List<String>, current: String?, towardsNewer: Boolean): String? {
    if (matches.isEmpty()) return null
    val i = matches.indexOf(current)
    if (i < 0) return matches.last()
    val n = matches.size
    return matches[if (towardsNewer) (i + 1) % n else (i - 1 + n) % n]
}

/** Whether the search should keep paging older history: there may be more, and the cap is not reached. */
fun shouldLoadMoreForSearch(loadedCount: Int, hasMore: Boolean): Boolean = hasMore && loadedCount < MAX_SEARCH_MESSAGES
