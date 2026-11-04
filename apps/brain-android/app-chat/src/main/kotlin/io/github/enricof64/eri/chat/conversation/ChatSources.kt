package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.ChatSource

/**
 * The per-user chat preferences cached on the device (SPEC §37.3): the server
 * is the source of truth (`GET/PUT /v1/app/chat/prefs`), the cache makes the
 * first frame right before it answers.
 */
interface ChatPrefsStore {
    /** null = never loaded on this device. */
    fun showThinking(): Boolean?
    fun setShowThinking(on: Boolean)
}

/** Process-only store (tests, previews). */
class MemoryChatPrefsStore(private var value: Boolean? = null) : ChatPrefsStore {
    override fun showThinking(): Boolean? = value
    override fun setShowThinking(on: Boolean) { value = on }
}

/** What tapping a source does (SPEC §37.1). */
sealed interface SourceAction {
    /** A web page, or a Brain document's own app: the browser. */
    data class OpenUrl(val url: String) : SourceAction
    /** A Brain document: fetched and shown in the app. */
    data class OpenDocument(val docId: String, val userId: String?) : SourceAction
    data object None : SourceAction
}

/** The cited Brain document shown in a sheet: loading, then its title and text. */
data class SourcePreview(
    val source: ChatSource,
    val loading: Boolean = true,
    val title: String = source.title,
    val text: String = "",
    /** «Apri»: the document in its own app. */
    val link: String? = source.link?.takeIf { ChatSources.isWebUrl(it) },
    /** SPEC §153.3: the passage the answer used, as a range of [text] (-1 = none): highlighted, scrolled to. */
    val hitStart: Int = -1,
    val hitEnd: Int = -1,
    /** The range is the source's quote (not just its chunk). */
    val atQuote: Boolean = false,
)

/** SPEC §153.3: a document's text with the passage the answer used located in it. */
data class LocatedText(val text: String, val hitStart: Int = -1, val hitEnd: Int = -1, val atQuote: Boolean = false)

/** Pure helpers of the citations (SPEC §37.1): unit-tested without Android. */
object ChatSources {

    fun isWebUrl(url: String?): Boolean {
        val u = url?.trim()?.lowercase() ?: return false
        return u.startsWith("https://") || u.startsWith("http://")
    }

    fun action(s: ChatSource): SourceAction {
        if (s.isBrain) {
            s.docId?.takeIf { it.isNotBlank() }?.let { return SourceAction.OpenDocument(it, s.userId?.takeIf { u -> u.isNotBlank() }) }
            return s.link?.takeIf(::isWebUrl)?.let { SourceAction.OpenUrl(it.trim()) } ?: SourceAction.None
        }
        return (s.url?.takeIf(::isWebUrl) ?: s.link?.takeIf(::isWebUrl))?.let { SourceAction.OpenUrl(it.trim()) } ?: SourceAction.None
    }

    /** The domain the chip shows: `domain`, else the URL's host (no `www.`); a Brain document: its connector. */
    fun domain(s: ChatSource): String {
        s.domain?.trim()?.takeIf { it.isNotEmpty() }?.let { return it.removePrefix("www.") }
        if (s.isBrain) return s.source?.trim()?.takeIf { it.isNotEmpty() } ?: ChatSource.KIND_BRAIN
        val host = s.url?.substringAfter("://", "")?.substringBefore('/')?.substringBefore('?')?.substringAfterLast('@')
            ?.substringBefore(':')
        return host?.removePrefix("www.")?.takeIf { it.isNotEmpty() } ?: s.title
    }

    /** The round badge's letter: the domain's first letter or digit, upper case (no favicon service, SPEC §37.1). */
    fun badge(s: ChatSource): String =
        (domain(s).firstOrNull { it.isLetterOrDigit() } ?: s.title.firstOrNull { it.isLetterOrDigit() } ?: '#').uppercase()

    /** Titles longer than [max] characters end in «…». */
    fun shortTitle(title: String, max: Int = 48): String {
        val t = title.trim()
        return if (t.length <= max) t else t.take(max - 1).trimEnd() + "…"
    }

    /** A regex finding [quote] in a text, whitespace and case aside; null when too short. */
    fun quoteRegex(quote: String?): Regex? {
        val words = quote.orEmpty().split(Regex("\\s+")).filter { it.isNotEmpty() }
        if (words.joinToString(" ").length < 4) return null
        return Regex(words.joinToString("\\s+") { Regex.escape(it) }, RegexOption.IGNORE_CASE)
    }

    /**
     * SPEC §153.3: the document's text (its chunks, as [io.github.enricof64.eri.shared.history.BrainDocument.text])
     * with the passage the answer used: the chunk whose index is the source's `chunk`, else the first holding its
     * `quote`; inside it the quote when it is there, else the whole chunk.
     */
    fun locate(doc: io.github.enricof64.eri.shared.history.BrainDocument, s: ChatSource): LocatedText {
        val parts = doc.chunks.mapIndexedNotNull { i, c -> c.text.trim().takeIf { it.isNotEmpty() }?.let { (c.index ?: i) to it } }
        val sb = StringBuilder()
        val starts = IntArray(parts.size)
        parts.forEachIndexed { i, (_, t) ->
            if (i > 0) sb.append("\n\n")
            starts[i] = sb.length
            sb.append(t)
        }
        val text = sb.toString()
        val rx = quoteRegex(s.quote)
        var hit = s.chunk?.let { want -> parts.indexOfFirst { it.first == want } } ?: -1
        if (rx != null && (hit < 0 || rx.find(parts[hit].second) == null)) {
            val q = parts.indexOfFirst { rx.find(it.second) != null }
            if (q >= 0) hit = q
        }
        if (hit < 0) return LocatedText(text)
        val m = rx?.find(parts[hit].second)
        return if (m != null) LocatedText(text, starts[hit] + m.range.first, starts[hit] + m.range.last + 1, atQuote = true)
        else LocatedText(text, starts[hit], starts[hit] + parts[hit].second.length)
    }

    /** The numbers a marker may point to: the sources' `n`. */
    fun numbers(sources: List<ChatSource>): Set<Int> = sources.mapNotNullTo(HashSet()) { s -> s.n.takeIf { it > 0 } }
}
