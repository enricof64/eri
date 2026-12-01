// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.artifacts

import kotlinx.coroutines.CoroutineScope
import io.github.enricof64.eri.shared.history.ArtifactRef
import io.github.enricof64.eri.shared.history.ArtifactSummary
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class ArtifactLibraryState(
    val items: List<ArtifactSummary> = emptyList(),
    val nextBefore: Double? = null,
    val loading: Boolean = false,
    val loadingMore: Boolean = false,
    val error: String? = null,
    /** What the search field holds; blank = every loaded artifact. */
    val query: String = "",
) {
    val canLoadMore: Boolean get() = nextBefore != null && !loading && !loadingMore

    /** The loaded artifacts that match [query] (the search covers the pages loaded so far: the server has no search route for artifacts). */
    val visible: List<ArtifactSummary> get() = ArtifactSearch.filter(items, query)
}

/** Client-side search over the artifacts already loaded: every word must appear in the title, type, language or conversation title. */
object ArtifactSearch {
    fun matches(a: ArtifactSummary, query: String): Boolean {
        val words = query.trim().lowercase().split(Regex("\\s+")).filter { it.isNotEmpty() }
        if (words.isEmpty()) return true
        val hay = listOfNotNull(a.title, a.type, a.language, a.conversationTitle).joinToString(" ").lowercase()
        return words.all { it in hay }
    }

    fun filter(items: List<ArtifactSummary>, query: String): List<ArtifactSummary> =
        if (query.isBlank()) items else items.filter { matches(it, query) }
}

/** The "Artifacts" page of the side panel: every artifact across conversations (`GET /v1/artifacts`). */
class ArtifactLibraryModel(
    private val scope: CoroutineScope,
    private val source: ArtifactSource,
    private val describe: (Throwable) -> String,
) {

    private val _state = MutableStateFlow(ArtifactLibraryState())
    val state: StateFlow<ArtifactLibraryState> = _state.asStateFlow()

    fun setQuery(query: String) = _state.update { it.copy(query = query) }

    fun refresh() {
        _state.update { it.copy(loading = true, error = null) }
        scope.launch {
            try {
                val page = source.all(null)
                _state.update { ArtifactLibraryState(page.results, page.nextBefore, query = it.query) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, error = describe(e)) }
            }
        }
    }

    fun loadMore() {
        val s = _state.value
        if (!s.canLoadMore) return
        _state.update { it.copy(loadingMore = true) }
        scope.launch {
            try {
                val page = source.all(s.nextBefore)
                _state.update { cur ->
                    val known = cur.items.mapTo(HashSet()) { it.id }
                    cur.copy(items = cur.items + page.results.filter { it.id !in known }, nextBefore = page.nextBefore, loadingMore = false)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loadingMore = false, error = describe(e)) }
            }
        }
    }

    companion object {
        /** The viewer opens the newest version of a listed artifact, inside its conversation. */
        fun refOf(a: ArtifactSummary): ArtifactRef =
            ArtifactRef(a.id, a.latestVersion, a.type, a.title, a.language, a.conversationId)
    }
}
