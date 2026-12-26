// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/**
 * Search without the server, and what the search screen shows for each situation. All pure: the screen only draws a [SearchState].
 * Folding is the same on both sides of a comparison (case and the usual Latin accents), so "Résumé" finds "resume" offline too.
 */
object SearchFold {
    private const val from = "àáâãäåāăąçćĉċčďđèéêëēĕėęěĝğġģĥħìíîïĩīĭįıĵķĺļľłñńņňòóôõöøōŏőŕŗřśŝşšţťŧùúûüũūŭůűųŵýÿŷźżž"
    private const val to = "aaaaaaaaacccccddeeeeeeeeegggghhiiiiiiiiijklllllnnnnoooooooooorrrssssttttuuuuuuuuuuwyyyzzz"
    private val map: Map<Char, Char> = HashMap<Char, Char>().also { m -> from.forEachIndexed { i, c -> m[c] = to[i] } }

    fun fold(s: String): String {
        val b = StringBuilder(s.length)
        for (ch in s.lowercase()) b.append(map[ch] ?: ch)
        return b.toString()
    }

    /** The words of a query, folded; a file matches when it holds every one. */
    fun tokens(query: String): List<String> = fold(query).split(' ', '\t').filter { it.isNotEmpty() }
}

/** The items the phone already knows (built from the cached folder pages). [search] looks at the name first, then at the whole path. */
class LocalSearchIndex(val entries: List<Entry>) {
    private class Row(val entry: Entry, val name: String, val path: String)
    private val rows = entries.map { Row(it, SearchFold.fold(it.item.name), SearchFold.fold(it.path)) }

    val size: Int get() = rows.size

    fun search(query: String, space: String? = null, limit: Int = 50): List<Entry> {
        val tokens = SearchFold.tokens(query)
        if (tokens.isEmpty()) return emptyList()
        val whole = tokens.joinToString(" ")
        return rows.asSequence()
            .filter { space == null || it.entry.item.space == space }
            .filter { r -> tokens.all { it in r.name || it in r.path } }
            .map { r ->
                // 0 name equals the query, 1 name starts with it, 2 every word in the name, 3 the words are in the path
                val rank = when {
                    r.name == whole -> 0
                    r.name.startsWith(whole) -> 1
                    tokens.all { it in r.name } -> 2
                    else -> 3
                }
                rank to r
            }
            .sortedWith(compareBy({ it.first }, { it.second.entry.item.isDir.not() }, { it.second.name }))
            .take(limit.coerceAtLeast(1))
            .map { it.second.entry }
            .toList()
    }
}

/** What the filename screen shows. */
sealed interface SearchState {
    /** Nothing typed. [indexed] = how many items the phone knows (the hint says so when the server is out of reach). */
    data class Idle(val indexed: Int) : SearchState
    /** The server has not answered yet: what the phone already knows is shown at once. */
    data class Searching(val local: List<Entry>) : SearchState
    /** [source] says whether the list is the live answer, the last saved answer, or only what this phone remembers. */
    data class Results(val items: List<Entry>, val source: SearchSource, val offline: FilesOffline? = null) : SearchState
    /** [online] false = nothing in the offline copy, which is not the same as "nothing exists". */
    data class Empty(val online: Boolean) : SearchState
    data class Failed(val error: FilesError) : SearchState
}

enum class SearchSource { SERVER, SAVED_ANSWER, THIS_PHONE }

object SearchReducer {
    /**
     * [remote] null = the request is still running. A transient failure (no network, timeout, busy) falls back to the local list;
     * any other failure (sign-in, forbidden) is shown as it is and never hidden behind old data.
     */
    fun reduce(query: String, local: List<Entry>, remote: FilesLoad<List<Entry>>?, indexed: Int): SearchState {
        if (query.isBlank()) return SearchState.Idle(indexed)
        return when (remote) {
            null -> SearchState.Searching(local)
            is FilesLoad.Failed ->
                if (remote.error.retry != Retry.LATER) SearchState.Failed(remote.error)
                else if (local.isEmpty()) SearchState.Empty(online = false)
                else SearchState.Results(local, SearchSource.THIS_PHONE)
            is FilesLoad.Ready -> {
                val merged = merge(remote.data, local)
                when {
                    merged.isEmpty() -> SearchState.Empty(online = remote.offline == null)
                    remote.offline != null -> SearchState.Results(merged, SearchSource.SAVED_ANSWER, remote.offline)
                    else -> SearchState.Results(merged, SearchSource.SERVER)
                }
            }
        }
    }

    /** The server's list first (it knows files the phone never opened), then what only the phone knows, without a repeat. */
    fun merge(remote: List<Entry>, local: List<Entry>): List<Entry> {
        val seen = HashSet<String>()
        fun id(e: Entry) = (e.item.space ?: "") + "/" + e.item.id
        return (remote + local).filter { seen.add(id(it)) }
    }
}

/** The semantic answer card. Offered only when the backend has [Capability.SEMANTIC_SEARCH]: the native server has no such route. */
sealed interface AskState {
    data object Idle : AskState
    data object Working : AskState
    data class Answer(val answer: SemanticAnswer) : AskState
    /** The Brain found nothing worth a card and no file. */
    data object NothingFound : AskState
    data object Offline : AskState
    data class Failed(val error: FilesError) : AskState

    companion object {
        fun of(a: SemanticAnswer): AskState = if (a.text.isBlank() && a.sources.isEmpty() && a.hits.isEmpty()) NothingFound else Answer(a)
        fun of(e: FilesError): AskState = if (e.retry == Retry.LATER) Offline else Failed(e)
    }
}
