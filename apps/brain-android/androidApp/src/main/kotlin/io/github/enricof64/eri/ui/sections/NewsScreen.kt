package io.github.enricof64.eri.ui.sections

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.ThumbDown
import androidx.compose.material.icons.rounded.ThumbUp
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.news.NewsPage
import io.github.enricof64.eri.shared.news.NewsStory
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class NewsUi(
    val status: Load<NewsPage> = Load.Loading,
    val message: String? = null,
)

class NewsViewModel(app: AppContainer) : SectionViewModel(app) {
    private val _state = MutableStateFlow(NewsUi())
    val state: StateFlow<NewsUi> = _state.asStateFlow()

    init { reload() }
    override fun onProfileChanged() { _state.value = NewsUi(); reload() }

    fun reload() {
        val prev = _state.value.status as? Load.Ok
        _state.update { it.copy(status = prev?.copy(refreshing = true) ?: Load.Loading) }
        viewModelScope.launch {
            val r = try {
                Load.Ok(repo.api().newsItems())
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Notizie non disponibili")
            }
            _state.update { it.copy(status = r) }
        }
    }

    fun feedback(story: NewsStory, action: String) {
        guard({ msg -> _state.update { it.copy(message = msg) } }) {
            repo.api().newsFeedback(story.id, action)
            // Update the UI: remove the story from the visible list
            val current = (_state.value.status as? Load.Ok)?.data ?: return@guard
            val updated = current.copy(
                stories = current.stories.filterNot { it.id == story.id }
            )
            _state.update { it.copy(status = Load.Ok(updated, false), message = when (action) {
                "read" -> "Letto"
                "hide" -> "Nascosto"
                "up" -> "Mi piace"
                "down" -> "Non mi piace"
                "less" -> "Meno così"
                else -> "Aggiornato"
            }) }
        }
    }

    fun consumeMessage() = _state.update { it.copy(message = null) }
}

@Composable
fun NewsScreen() {
    val app = LocalContext.current.container
    val vm = viewModel { NewsViewModel(app) }
    val ui by vm.state.collectAsStateWithLifecycle()
    val context = LocalContext.current
    SnackMessage(ui.message, vm::consumeMessage)

    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            SectionHeader("News", "Le notizie dai tuoi feed, filtrate")
            LoadBox(ui.status, onRetry = vm::reload) { page, refreshing ->
                if (!page.stories.isEmpty() || page.lowCount > 0 || page.hiddenCount > 0) {
                    PullToRefreshBox(isRefreshing = refreshing, onRefresh = vm::reload, modifier = Modifier.fillMaxSize()) {
                        LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding, horizontalAlignment = Alignment.CenterHorizontally) {
                            // Group stories by section, with priority sections first
                            val grouped = page.stories.groupBy { it.section }
                            val sections = page.prioritySections.filter { it in grouped } + (grouped.keys - page.prioritySections.toSet())
                            sections.forEach { section ->
                                val stories = grouped[section] ?: emptyList()
                                item(key = "section-$section") {
                                    SectionOverline(section)
                                }
                                items(stories, key = { it.id }) { story ->
                                    NewsStoryRow(story, { vm.feedback(story, it); openLink(context, story.url) })
                                }
                            }
                        }
                    }
                } else if (page.stories.isEmpty()) {
                    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.padding(Space.lg)) {
                            Text("Collega FreshRSS da Impostazioni → Connettori (dashboard) per vedere le notizie.", style = MaterialTheme.typography.bodyMedium)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun SectionOverline(section: String) {
    Text(
        section,
        style = MaterialTheme.typography.labelSmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.sm)
    )
}

@Composable
private fun NewsStoryRow(story: NewsStory, onAction: (String) -> Unit) {
    val uri = androidx.compose.ui.platform.LocalUriHandler.current
    Column(
        Modifier.widthIn(max = 900.dp).fillMaxWidth().padding(horizontal = Space.md, vertical = Space.sm)
    ) {
        // Title
        Text(
            story.title,
            style = MaterialTheme.typography.bodyLarge,
            color = MaterialTheme.colorScheme.onSurface,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.clickable {
                // only http(s) links from the feed; a bad URL must not crash the screen
                if (story.url.startsWith("http://") || story.url.startsWith("https://")) {
                    runCatching { uri.openUri(story.url) }
                }
                onAction("read")
            }
        )

        // Why/summary
        if (story.why.isNotBlank()) {
            Text(
                story.why,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(top = 4.dp)
            )
        }

        // Summary
        if (story.summary.isNotBlank()) {
            Text(
                story.summary,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(top = 2.dp)
            )
        }

        // Sources
        if (story.sources.isNotEmpty()) {
            val sourceText = story.sources.take(1).joinToString(", ") { it.feed } +
                (if (story.sources.size > 1) " +${story.sources.size - 1}" else "")
            Text(
                "Fonte: $sourceText",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(top = 6.dp)
            )
        }

        // Actions
        Row(
            Modifier.fillMaxWidth().padding(top = Space.sm),
            horizontalArrangement = Arrangement.spacedBy(Space.xs),
            verticalAlignment = Alignment.CenterVertically
        ) {
            AssistChip(
                onClick = { onAction("up") },
                label = { Text("👍") },
                modifier = Modifier.height(32.dp)
            )
            AssistChip(
                onClick = { onAction("down") },
                label = { Text("👎") },
                modifier = Modifier.height(32.dp)
            )
            AssistChip(
                onClick = { onAction("hide") },
                label = { Text("Nascondi") },
                modifier = Modifier.height(32.dp)
            )
        }
    }
}
