// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.artifacts

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chatui.artifacts.ArtifactSource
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
) {
    val canLoadMore: Boolean get() = nextBefore != null && !loading && !loadingMore
}

/** The "Artifacts" page of the side panel: every artifact across conversations (`GET /v1/artifacts`). */
class ArtifactLibraryViewModel(
    private val source: ArtifactSource,
    private val describe: (Throwable) -> String,
) : ViewModel() {

    private val _state = MutableStateFlow(ArtifactLibraryState())
    val state: StateFlow<ArtifactLibraryState> = _state.asStateFlow()

    fun refresh() {
        _state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            try {
                val page = source.all(null)
                _state.value = ArtifactLibraryState(page.results, page.nextBefore)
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
        viewModelScope.launch {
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
