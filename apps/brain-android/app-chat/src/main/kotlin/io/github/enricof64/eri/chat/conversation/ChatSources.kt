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
)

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

    /** The numbers a marker may point to: the sources' `n`. */
    fun numbers(sources: List<ChatSource>): Set<Int> = sources.mapNotNullTo(HashSet()) { s -> s.n.takeIf { it > 0 } }
}
