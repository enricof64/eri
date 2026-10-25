package io.github.enricof64.eri.ui.sections

import android.graphics.Bitmap
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.AssistChip
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.news.NewsAction
import io.github.enricof64.eri.news.NewsActions
import io.github.enricof64.eri.news.NewsSnapshot
import io.github.enricof64.eri.news.NewsThumbs
import io.github.enricof64.eri.news.NewsView
import io.github.enricof64.eri.news.NewsWork
import io.github.enricof64.eri.news.newsRepository
import io.github.enricof64.eri.shared.news.NewsStory
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.time.LocalTime

data class NewsUi(
    val snapshot: NewsSnapshot? = null,
    val filter: String? = null,
    val refreshing: Boolean = false,
    val message: String? = null,
)

/** [context] is the application context (no Activity leak). */
@android.annotation.SuppressLint("StaticFieldLeak")
class NewsViewModel(app: AppContainer, private val context: android.content.Context) : SectionViewModel(app) {
    private val feed = newsRepository(context)
    private val _state = MutableStateFlow(NewsUi())
    val state: StateFlow<NewsUi> = _state.asStateFlow()

    init {
        _state.value = NewsUi(feed.cached(), feed.filter())
        load(force = false)
    }

    override fun onProfileChanged() {
        _state.value = NewsUi(feed.cached(), feed.filter())
        load(force = false)
    }

    fun load(force: Boolean, refreshServer: Boolean = false) {
        _state.update { it.copy(refreshing = true) }
        viewModelScope.launch {
            try {
                val s = NewsWork.refreshNow(context, force, refreshServer)
                _state.update {
                    it.copy(
                        snapshot = s,
                        refreshing = false,
                        message = if (s.failed && force) "Offline: mostro le ultime notizie salvate" else null
                    )
                }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                _state.update { it.copy(refreshing = false) }
            }
        }
    }

    fun setFilter(section: String?) {
        feed.setFilter(section)
        NewsWork.redrawWidgets(context)
        _state.update { it.copy(filter = section) }
    }

    fun open(story: NewsStory) {
        NewsActions.open(context, story.id, story.url)
        _state.update { it.copy(snapshot = feed.cached() ?: it.snapshot) }
    }

    fun feedback(story: NewsStory, action: NewsAction) {
        NewsActions.feedback(context, story.id, action)
        val newSnapshot = feed.cached()
        _state.update {
            it.copy(
                snapshot = newSnapshot ?: it.snapshot,
                message = when (action) {
                    NewsAction.UP -> "Mi piace"
                    NewsAction.DOWN -> "Non mi piace"
                    NewsAction.LESS -> "Meno così"
                    NewsAction.READ -> null
                }
            )
        }
    }

    fun consumeMessage() = _state.update { it.copy(message = null) }
}

@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
fun NewsScreen() {
    val context = LocalContext.current
    val app = context.container
    val vm = viewModel { NewsViewModel(app, context.applicationContext) }
    val ui by vm.state.collectAsStateWithLifecycle()
    SnackMessage(ui.message, vm::consumeMessage)

    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            SectionHeader("News", "Le notizie dai tuoi feed, filtrate")

            val s = ui.snapshot
            if (s == null && ui.refreshing) {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator()
                }
            } else if (s?.noProfile == true) {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.padding(Space.lg)) {
                        Text("Configura un profilo per vedere le notizie.", style = MaterialTheme.typography.bodyMedium)
                    }
                }
            } else {
                // Header with edition label and refresh button
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.sm),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(Space.sm)
                ) {
                    if (s != null) {
                        TextButton(onClick = { NewsActions.openEdition(context, s.conversationId) }) {
                            Text(NewsView.editionLabel(NewsView.edition(s.editions, LocalTime.now())))
                        }
                        if (s.failed) {
                            Text(" · offline", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                    Box(Modifier.weight(1f))
                    IconButton(onClick = { vm.load(force = true, refreshServer = true) }) {
                        Icon(Icons.Rounded.Refresh, "Aggiorna")
                    }
                }

                // Filter chips
                if (s != null) {
                    Row(
                        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = Space.md, vertical = Space.sm),
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        FilterChip(
                            selected = ui.filter == null,
                            onClick = { vm.setFilter(null) },
                            label = { Text("Tutte") }
                        )
                        NewsView.filterChoices(s).forEach { choice ->
                            FilterChip(
                                selected = ui.filter == choice,
                                onClick = { vm.setFilter(choice) },
                                label = { Text(choice) }
                            )
                        }
                    }
                }

                // Content with PullToRefreshBox
                if (s != null) {
                    PullToRefreshBox(
                        isRefreshing = ui.refreshing,
                        onRefresh = { vm.load(force = true, refreshServer = true) },
                        modifier = Modifier.fillMaxSize()
                    ) {
                        val grouped = NewsView.grouped(s, ui.filter)
                        if (grouped.isEmpty()) {
                            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                                Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.padding(Space.lg)) {
                                    val noMsg = if (ui.filter != null) {
                                        "Nessuna notizia in questa sezione."
                                    } else {
                                        "Nessuna notizia. Collega FreshRSS da Impostazioni → Connettori (dashboard)."
                                    }
                                    Text(noMsg, style = MaterialTheme.typography.bodyMedium)
                                }
                            }
                        } else {
                            LazyColumn(
                                Modifier.fillMaxSize(),
                                contentPadding = ListBottomPadding,
                                horizontalAlignment = Alignment.CenterHorizontally
                            ) {
                                grouped.forEach { group ->
                                    item(key = "section-${group.section}") {
                                        Text(
                                            group.section,
                                            style = MaterialTheme.typography.labelSmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                            modifier = Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.sm)
                                        )
                                    }
                                    items(group.stories, key = { it.id }) { story ->
                                        val now = System.currentTimeMillis()
                                        NewsStoryRow(story, now, onOpen = { vm.open(story) }) { action ->
                                            vm.feedback(story, action)
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun NewsStoryRow(
    story: NewsStory,
    now: Long,
    onOpen: () -> Unit,
    onAction: (NewsAction) -> Unit
) {
    val context = LocalContext.current
    val thumb by produceState<Bitmap?>(null, story.id) {
        value = withContext(Dispatchers.IO) {
            NewsThumbs.load(context, story.id)
        }
    }

    Column(
        Modifier.widthIn(max = 900.dp).fillMaxWidth().padding(horizontal = Space.md, vertical = Space.sm)
    ) {
        Row(
            horizontalArrangement = Arrangement.spacedBy(Space.md),
            verticalAlignment = Alignment.Top
        ) {
            // Thumbnail
            if (thumb != null) {
                Image(
                    thumb!!.asImageBitmap(),
                    contentDescription = null,
                    modifier = Modifier.size(64.dp).clip(RoundedCornerShape(10.dp)),
                    contentScale = ContentScale.Crop
                )
            }

            // Title and metadata
            Column(Modifier.weight(1f)) {
                Text(
                    story.title,
                    style = MaterialTheme.typography.bodyLarge,
                    fontWeight = if (story.state != "read") FontWeight.SemiBold else FontWeight.Normal,
                    color = if (story.state == "read") MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.clickable { onOpen() }
                )

                // Summary / why
                val summaryText = story.summary.ifBlank { story.why }
                if (summaryText.isNotBlank()) {
                    Text(
                        summaryText,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.padding(top = 2.dp)
                    )
                }

                // Meta line: source · time ago
                val metaParts = listOf(
                    NewsView.source(story),
                    NewsView.ago(story.published, now)
                ).filter { it.isNotBlank() }
                if (metaParts.isNotEmpty()) {
                    Text(
                        metaParts.joinToString(" · "),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.padding(top = 2.dp)
                    )
                }
            }
        }

        // Action chips
        Row(
            Modifier.fillMaxWidth().padding(top = Space.sm),
            horizontalArrangement = Arrangement.spacedBy(Space.xs),
            verticalAlignment = Alignment.CenterVertically
        ) {
            AssistChip(
                onClick = { onAction(NewsAction.UP) },
                label = { Text(if (story.feedback == "up") "👍 ✓" else "👍") },
                modifier = Modifier.height(32.dp)
            )
            AssistChip(
                onClick = { onAction(NewsAction.DOWN) },
                label = { Text("👎") },
                modifier = Modifier.height(32.dp)
            )
            AssistChip(
                onClick = { onAction(NewsAction.LESS) },
                label = { Text("Meno così") },
                modifier = Modifier.height(32.dp)
            )
        }
    }
}
