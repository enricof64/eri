package io.github.enricof64.eri.ui.sections

import android.graphics.Bitmap
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.MoreHoriz
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.news.NewsDesign
import io.github.enricof64.eri.news.NewsPalette
import io.github.enricof64.eri.news.NewsTokens
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.R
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
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.brainshell.sections.SnackMessage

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

    fun saveTopics(section: String, text: String) {
        viewModelScope.launch {
            try {
                val topics = text.split(',', '\n')
                    .map { it.trim() }
                    .filter { it.isNotBlank() }
                val updated = feed.saveSubtopics(section, topics)
                _state.update {
                    it.copy(snapshot = updated ?: it.snapshot)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                _state.update {
                    it.copy(message = context.getString(R.string.news_topics_error))
                }
            }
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

    val s = ui.snapshot
    val tk = NewsPalette.of(BrainTheme.colors.isDark)

    Box(
        Modifier
            .fillMaxSize()
            .background(c(tk.ground))
    ) {
        Column(Modifier.fillMaxSize()) {
            if (s == null && ui.refreshing) {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator()
                }
            } else if (s?.noProfile == true) {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.padding(Space.lg)) {
                        Text("Configura un profilo per vedere le notizie.", style = MaterialTheme.typography.bodyMedium, color = c(tk.text2))
                    }
                }
            } else {
                // Header: EriOrb + title + subtitle + refresh button
                Row(
                    Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    EriOrb(size = 36.dp, animate = false)
                    Column(Modifier.weight(1f)) {
                        Text(
                            "ERI News",
                            fontSize = 17.sp,
                            fontWeight = FontWeight.Bold,
                            color = c(tk.text)
                        )
                        if (s != null) {
                            Text(
                                NewsDesign.subtitle(s, LocalTime.now(), System.currentTimeMillis()),
                                fontSize = 12.5.sp,
                                color = c(tk.text2),
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                        }
                    }
                    Box(
                        Modifier
                            .size(44.dp)
                            .clip(CircleShape)
                            .background(c(tk.buttonBg))
                            .clickable(role = Role.Button, onClickLabel = "Aggiorna") { vm.load(force = true, refreshServer = true) },
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            Icons.Rounded.Refresh,
                            contentDescription = "Aggiorna",
                            tint = c(tk.buttonIcon),
                            modifier = Modifier.size(20.dp)
                        )
                    }
                }

                // Filter chips
                if (s != null) {
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .horizontalScroll(rememberScrollState())
                            .padding(horizontal = 16.dp),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        // "Per te" chip
                        FilterChipContent(
                            selected = ui.filter == null,
                            label = "Per te",
                            onClick = { vm.setFilter(null) },
                            tk = tk
                        )
                        // Section filter chips
                        NewsView.filterChoices(s).forEach { choice ->
                            FilterChipContent(
                                selected = ui.filter == choice,
                                label = choice,
                                onClick = { vm.setFilter(choice) },
                                tk = tk
                            )
                        }
                        // Edit subtopics chip (only when a filter is selected)
                        ui.filter?.let { section ->
                            EditSubtopicsChip(
                                section = section,
                                vm = vm,
                                tk = tk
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
                        val page = NewsDesign.page(s, ui.filter)
                        val labels = NewsDesign.sectionLabels(page.featured, page.rest, ui.filter)
                        val topicLabels = NewsDesign.topicLabels(s, ui.filter, listOfNotNull(page.featured) + page.rest)
                        val now = System.currentTimeMillis()

                        if (page.featured == null && page.rest.isEmpty()) {
                            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                                Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.padding(Space.lg)) {
                                    val noMsg = if (ui.filter != null) {
                                        "Nessuna notizia in questa sezione."
                                    } else {
                                        "Nessuna notizia. Collega FreshRSS dalla dashboard web: Impostazioni → I miei collegamenti."
                                    }
                                    Text(noMsg, style = MaterialTheme.typography.bodyMedium, color = c(tk.text2))
                                }
                            }
                        } else {
                            LazyColumn(
                                Modifier
                                    .fillMaxHeight()
                                    .widthIn(max = 720.dp)
                                    .fillMaxWidth()
                                    .align(Alignment.TopCenter),
                                contentPadding = ListBottomPadding,
                                horizontalAlignment = Alignment.CenterHorizontally
                            ) {
                                // Featured card
                                if (page.featured != null) {
                                    item(key = "featured-${page.featured.id}") {
                                        FeaturedNewsCard(
                                            story = page.featured,
                                            now = now,
                                            onOpen = { vm.open(page.featured) },
                                            onFeedback = { vm.feedback(page.featured, it) },
                                            showLabel = ui.filter == null && page.featured.section.isNotBlank(),
                                            topicLabel = topicLabels.firstOrNull(),
                                            tk = tk
                                        )
                                    }
                                }

                                // List items with topic labels
                                page.rest.forEachIndexed { idx, story ->
                                    val sectionLabel = labels[idx]
                                    val topicLabel = if (topicLabels.size > idx + 1) topicLabels[idx + 1] else null
                                    if (topicLabel != null) item(key = "topic-${story.id}") {
                                            Text(
                                                topicLabel,
                                                fontSize = 11.sp,
                                                fontWeight = FontWeight.SemiBold,
                                                letterSpacing = 0.08.em,
                                                color = c(tk.accent),
                                                modifier = Modifier
                                                    .fillMaxWidth()
                                                    .widthIn(max = 688.dp)
                                                    .padding(horizontal = 16.dp, vertical = 12.dp)
                                            )
                                    }
                                    item(key = story.id) {
                                        NewsListItem(
                                            story = story,
                                            label = sectionLabel,
                                            now = now,
                                            onOpen = { vm.open(story) },
                                            onFeedback = { vm.feedback(story, it) },
                                            tk = tk
                                        )
                                    }
                                }

                                // Footer
                                val footer = NewsDesign.footer(s, LocalTime.now())
                                if (footer != null) {
                                    item(key = "footer") {
                                        NewsFooterItem(
                                            text = footer,
                                            onClickRead = { NewsActions.openEdition(context, s.conversationId) },
                                            tk = tk
                                        )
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
private fun FilterChipContent(
    selected: Boolean,
    label: String,
    onClick: () -> Unit,
    tk: NewsTokens
) {
    // 34 dp pill, 48 dp touch target
    Box(
        Modifier
            .heightIn(min = 48.dp)
            .selectable(selected = selected, role = Role.Tab, onClick = onClick),
        contentAlignment = Alignment.Center
    ) {
        val pill = Modifier.height(34.dp).clip(RoundedCornerShape(17.dp))
        Box(
            (if (selected) pill.background(c(tk.chipSelectedBg))
            else pill.border(1.dp, c(tk.chipBorder), RoundedCornerShape(17.dp)))
                .padding(horizontal = 14.dp),
            contentAlignment = Alignment.Center
        ) {
            Text(
                label,
                fontSize = 13.sp,
                fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Medium,
                color = c(if (selected) tk.chipSelectedText else tk.chipText)
            )
        }
    }
}

@Composable
private fun EditSubtopicsChip(
    section: String,
    vm: NewsViewModel,
    tk: NewsTokens
) {
    val context = LocalContext.current
    var dialogOpen by remember { mutableStateOf(false) }

    Box(
        Modifier
            .heightIn(min = 48.dp)
            .clickable { dialogOpen = true },
        contentAlignment = Alignment.Center
    ) {
        Box(
            Modifier
                .height(34.dp)
                .clip(RoundedCornerShape(17.dp))
                .border(1.dp, c(tk.chipBorder), RoundedCornerShape(17.dp))
                .padding(horizontal = 14.dp),
            contentAlignment = Alignment.Center
        ) {
            Row(
                Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                Text(
                    stringResource(Res.string.news_topics_edit),
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Medium,
                    color = c(tk.chipText)
                )
                Icon(
                    Icons.Rounded.Edit,
                    contentDescription = null,
                    tint = c(tk.chipText),
                    modifier = Modifier.size(14.dp)
                )
            }
        }
    }

    if (dialogOpen) {
        val repo = newsRepository(context)
        val snapshot = repo.cached()
        val currentTopics = if (snapshot != null) NewsView.topicsOf(snapshot, section) else emptyList()
        var topicsText by remember { mutableStateOf(currentTopics.joinToString(", ")) }

        androidx.compose.material3.AlertDialog(
            onDismissRequest = { dialogOpen = false },
            title = {
                Text(stringResource(Res.string.news_topics_title, section))
            },
            text = {
                Column {
                    androidx.compose.material3.OutlinedTextField(
                        value = topicsText,
                        onValueChange = { topicsText = it },
                        modifier = Modifier.fillMaxWidth(),
                        supportingText = {
                            Text(stringResource(Res.string.news_topics_hint), fontSize = 12.sp)
                        }
                    )
                }
            },
            confirmButton = {
                androidx.compose.material3.TextButton(
                    onClick = {
                        vm.saveTopics(section, topicsText)
                        dialogOpen = false
                    }
                ) {
                    Text(stringResource(Res.string.news_save))
                }
            },
            dismissButton = {
                androidx.compose.material3.TextButton(
                    onClick = { dialogOpen = false }
                ) {
                    Text(stringResource(Res.string.news_cancel))
                }
            }
        )
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun FeaturedNewsCard(
    story: NewsStory,
    now: Long,
    onOpen: () -> Unit,
    onFeedback: (NewsAction) -> Unit,
    showLabel: Boolean,
    topicLabel: String? = null,
    tk: NewsTokens
) {
    val context = LocalContext.current
    val thumb by produceState<Bitmap?>(null, story.id) {
        value = withContext(Dispatchers.IO) {
            NewsThumbs.loadWide(context, story.id)
        }
    }
    var menuOpen by remember { mutableStateOf(false) }

    Box(
        Modifier
            .widthIn(max = 688.dp)
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 8.dp)
            .clip(RoundedCornerShape(20.dp))
            .background(c(tk.featured))
            .combinedClickable(
                onClick = onOpen,
                onLongClick = { menuOpen = true },
                onLongClickLabel = "Altre azioni"
            )
    ) {
        Column {
            // Image
            Box(
                Modifier
                    .fillMaxWidth()
                    .height(168.dp)
                    .background(Brush.linearGradient(listOf(c(tk.placeholderA), c(tk.placeholderB))))
            ) {
                if (thumb != null) {
                    Image(
                        bitmap = thumb!!.asImageBitmap(),
                        contentDescription = null,
                        modifier = Modifier.fillMaxSize(),
                        contentScale = ContentScale.Crop
                    )
                }
            }

            // Body
            Column(
                Modifier.padding(start = 14.dp, end = 14.dp, top = 12.dp, bottom = 14.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                // Topic label
                if (topicLabel != null) {
                    Text(
                        topicLabel,
                        fontSize = 11.5.sp,
                        fontWeight = FontWeight.SemiBold,
                        letterSpacing = 0.08.em,
                        color = c(tk.accent)
                    )
                }

                // Section label
                val label = if (showLabel && story.section.isNotBlank()) {
                    "${story.section.uppercase()} · IN PRIMO PIANO"
                } else {
                    "IN PRIMO PIANO"
                }
                Text(
                    label,
                    fontSize = 11.5.sp,
                    fontWeight = FontWeight.SemiBold,
                    letterSpacing = 0.08.em,
                    color = c(tk.accent)
                )

                // Headline
                Text(
                    story.title,
                    fontFamily = FontFamily.Serif,
                    fontSize = 21.sp,
                    fontWeight = FontWeight.SemiBold,
                    lineHeight = 26.sp,
                    color = c(tk.text)
                )

                // Summary
                val summaryText = story.summary.ifBlank { story.why }
                if (summaryText.isNotBlank()) {
                    Text(
                        summaryText,
                        fontSize = 13.5.sp,
                        color = c(tk.summary),
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis
                    )
                }

                // Meta row
                Row(
                    Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    val firstFeed = story.sources.firstOrNull { it.feed.isNotBlank() }?.feed
                    if (firstFeed != null) {
                        Box(
                            Modifier
                                .size(16.dp)
                                .clip(RoundedCornerShape(4.dp))
                                .background(c(tk.badgeBg)),
                            contentAlignment = Alignment.Center
                        ) {
                            Text(
                                NewsDesign.badge(firstFeed),
                                fontSize = 9.sp,
                                fontWeight = FontWeight.Bold,
                                color = c(tk.badgeText)
                            )
                        }
                    }
                    Text(
                        NewsDesign.meta(story, now),
                        fontSize = 12.sp,
                        color = c(tk.text3),
                        modifier = Modifier.weight(1f)
                    )
                    MoreButton(
                        onClickLabel = "Altre azioni: ${story.title}",
                        onClick = { menuOpen = true },
                        tk = tk
                    )
                }
            }
        }

        StoryMenu(menuOpen, story, { menuOpen = false }, onOpen, onFeedback)
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun NewsListItem(
    story: NewsStory,
    label: String?,
    now: Long,
    onOpen: () -> Unit,
    onFeedback: (NewsAction) -> Unit,
    tk: NewsTokens
) {
    val context = LocalContext.current
    val thumb by produceState<Bitmap?>(null, story.id) {
        value = withContext(Dispatchers.IO) {
            NewsThumbs.load(context, story.id)
        }
    }
    var menuOpen by remember { mutableStateOf(false) }

    Box(
        Modifier
            .widthIn(max = 688.dp)
            .fillMaxWidth()
            .padding(horizontal = 16.dp)
            .combinedClickable(
                onClick = onOpen,
                onLongClick = { menuOpen = true },
                onLongClickLabel = "Altre azioni"
            )
    ) {
        Column {
            HorizontalDivider(color = c(tk.divider), thickness = 1.dp)

            Row(
                Modifier
                    .fillMaxWidth()
                    .padding(vertical = 12.dp),
                horizontalArrangement = Arrangement.spacedBy(12.dp),
                verticalAlignment = Alignment.Top
            ) {
                Column(
                    Modifier
                        .weight(1f)
                        .fillMaxWidth(),
                    verticalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    // Section label
                    if (label != null) {
                        Text(
                            label,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.SemiBold,
                            letterSpacing = 0.08.em,
                            color = c(tk.tones[NewsDesign.sectionTone(story.section)])
                        )
                    }

                    // Title
                    Text(
                        story.title,
                        fontSize = 15.sp,
                        fontWeight = if (story.state != "read") FontWeight.SemiBold else FontWeight.Normal,
                        lineHeight = 19.5.sp,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                        color = if (story.state == "read") c(tk.text3) else c(tk.text)
                    )

                    // Meta row
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(4.dp)
                    ) {
                        Text(
                            NewsDesign.meta(story, now),
                            fontSize = 12.sp,
                            color = c(tk.text3),
                            modifier = Modifier.weight(1f)
                        )
                        MoreButton(
                            onClickLabel = "Altre azioni: ${story.title}",
                            onClick = { menuOpen = true },
                            tk = tk
                        )
                    }
                }

                // Thumbnail
                Box(
                    Modifier
                        .size(72.dp)
                        .clip(RoundedCornerShape(14.dp))
                        .background(Brush.linearGradient(listOf(c(tk.placeholderA), c(tk.placeholderB))))
                ) {
                    if (thumb != null) {
                        Image(
                            bitmap = thumb!!.asImageBitmap(),
                            contentDescription = null,
                            modifier = Modifier.fillMaxSize(),
                            contentScale = ContentScale.Crop
                        )
                    }
                }
            }
        }

        StoryMenu(menuOpen, story, { menuOpen = false }, onOpen, onFeedback)
    }
}

@Composable
private fun NewsFooterItem(
    text: String,
    onClickRead: () -> Unit,
    tk: NewsTokens
) {
    Row(
        Modifier
            .widthIn(max = 688.dp)
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 12.dp)
            .clip(RoundedCornerShape(18.dp))
            .background(c(tk.footerBg))
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp)
    ) {
        EriOrb(size = 22.dp, animate = false)
        Text(
            text,
            fontSize = 13.sp,
            color = c(tk.footerText),
            modifier = Modifier.weight(1f)
        )
        // 36 dp pill, 48 dp touch target
        Box(
            Modifier
                .heightIn(min = 48.dp)
                .clickable(role = Role.Button, onClickLabel = "Leggi la newsletter") { onClickRead() },
            contentAlignment = Alignment.Center
        ) {
            Box(
                Modifier
                    .height(36.dp)
                    .clip(RoundedCornerShape(18.dp))
                    .background(c(tk.chipSelectedBg))
                    .padding(horizontal = 14.dp),
                contentAlignment = Alignment.Center
            ) {
                Text(
                    "Leggi",
                    fontSize = 13.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = c(tk.chipSelectedText)
                )
            }
        }
    }
}

@Composable
private fun MoreButton(
    onClickLabel: String,
    onClick: () -> Unit,
    tk: NewsTokens
) {
    IconButton(onClick = onClick, modifier = Modifier.size(48.dp)) {
        Icon(
            Icons.Rounded.MoreHoriz,
            contentDescription = onClickLabel,
            tint = c(tk.text3),
            modifier = Modifier.size(20.dp)
        )
    }
}

/** Long-press / «⋯» actions on a story (they replaced the always-visible 👍/👎 chips). */
@Composable
private fun StoryMenu(
    expanded: Boolean,
    story: NewsStory,
    onDismiss: () -> Unit,
    onOpen: () -> Unit,
    onFeedback: (NewsAction) -> Unit
) {
    DropdownMenu(expanded = expanded, onDismissRequest = onDismiss) {
        DropdownMenuItem(text = { Text("Apri") }, onClick = { onDismiss(); onOpen() })
        DropdownMenuItem(
            text = { Text("${if (story.feedback == "up") "✓ " else ""}👍 Mi piace") },
            onClick = { onDismiss(); onFeedback(NewsAction.UP) }
        )
        DropdownMenuItem(text = { Text("👎 Non mi piace") }, onClick = { onDismiss(); onFeedback(NewsAction.DOWN) })
        DropdownMenuItem(text = { Text("Meno così") }, onClick = { onDismiss(); onFeedback(NewsAction.LESS) })
    }
}

/** A palette token (ARGB) as a Compose colour. */
private fun c(v: Long) = Color(v)
