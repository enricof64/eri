package io.github.enricof64.eri.news

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionParametersOf
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.lazy.LazyColumn
import androidx.glance.appwidget.lazy.items
import androidx.glance.appwidget.provideContent
import androidx.glance.appwidget.updateAll
import androidx.glance.background
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.ContentScale
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import io.github.enricof64.eri.R
import io.github.enricof64.eri.shared.news.NewsStory
import kotlinx.coroutines.withTimeoutOrNull

/**
 * ERI News widget: filtered feed in 2×2 → full page layout.
 * Displays top stories with optional thumbnails and quick-feedback actions.
 */
class NewsWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Responsive(setOf(SMALL, MEDIUM, LARGE))

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val repo = newsRepository(context)
        val snap = withTimeoutOrNull(LOAD_TIMEOUT_MS) { repo.load() } ?: repo.cached()
        val filter = repo.filter()

        // Load thumbnails for visible stories (up to 24)
        val thumbs: Map<Long, Bitmap> = snap?.let { s ->
            NewsView.visible(s, filter)
                .take(24)
                .mapNotNull { story ->
                    NewsThumbs.load(context, story.id)?.let { bitmap ->
                        story.id to bitmap
                    }
                }
                .toMap()
        }.orEmpty()

        provideContent {
            GlanceTheme {
                NewsContent(snap, filter, thumbs)
            }
        }
    }

    companion object {
        val SMALL = DpSize(110.dp, 110.dp)
        val MEDIUM = DpSize(NewsLayout.MEDIUM_W.dp, NewsLayout.MEDIUM_H.dp)
        val LARGE = DpSize(NewsLayout.LARGE_W.dp, NewsLayout.LARGE_H.dp)
        const val LOAD_TIMEOUT_MS = 15_000L
        const val MAX_ROWS = 60
    }
}

class NewsWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = NewsWidget()
}

// ── ActionCallbacks ─────────────────────────────────────────────────────────

class RefreshNewsAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        withTimeoutOrNull(NewsWidget.LOAD_TIMEOUT_MS) {
            NewsWork.refreshNow(context, force = true, refreshServer = true)
        }
        NewsWidget().update(context, glanceId)
    }
}

class CycleNewsFilterAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val repo = newsRepository(context)
        val snap = repo.cached()
        val choices = snap?.let { NewsView.filterChoices(it) }.orEmpty()
        val next = NewsView.nextFilter(repo.filter(), choices)
        repo.setFilter(next)
        NewsWidget().updateAll(context)
    }
}

private val NEWS_ID = ActionParameters.Key<Long>("news_id")
private val NEWS_ACTION = ActionParameters.Key<String>("news_action")

class NewsFeedbackAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val id = parameters[NEWS_ID] ?: return
        val actionStr = parameters[NEWS_ACTION] ?: return
        val action = NewsAction.fromWire(actionStr) ?: return
        NewsActions.feedback(context, id, action)
        NewsWidget().update(context, glanceId)
    }
}

class OpenEditionAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val conversationId = newsRepository(context).cached()?.conversationId
        NewsActions.openEdition(context, conversationId)
    }
}

// ── Widget Content ──────────────────────────────────────────────────────────

@Composable
private fun NewsContent(
    snap: NewsSnapshot?,
    filter: String?,
    thumbs: Map<Long, Bitmap>,
) {
    val context = LocalContext.current
    val size = LocalSize.current
    val layout = NewsLayout.forSize(size.width.value, size.height.value)
    val now = System.currentTimeMillis()

    Column(
        GlanceModifier
            .fillMaxSize()
            .background(GlanceTheme.colors.widgetBackground)
            .cornerRadius(24.dp)
            .padding(horizontal = 12.dp, vertical = 10.dp)
    ) {
        // Header with title, edition, filter pill, and refresh
        Row(
            GlanceModifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(GlanceModifier.defaultWeight()) {
                Text(
                    context.getString(R.string.news_widget_label),
                    style = TextStyle(
                        color = GlanceTheme.colors.primary,
                        fontSize = 16.sp,
                        fontWeight = FontWeight.Bold,
                    ),
                )
                if (snap != null) {
                    val editionLabel = NewsView.editionLabel(
                        NewsView.edition(snap.editions, java.time.LocalTime.now())
                    )
                    val subtitle = editionLabel +
                        (if (snap.failed) " · ${context.getString(R.string.news_offline)}" else "")
                    Text(
                        subtitle,
                        maxLines = 1,
                        style = TextStyle(
                            color = GlanceTheme.colors.onSurfaceVariant,
                            fontSize = 12.sp,
                        ),
                    )
                }
            }

            if (layout != NewsLayout.SMALL) {
                Spacer(GlanceModifier.width(8.dp))
                // Filter pill
                Box(
                    GlanceModifier
                        .cornerRadius(14.dp)
                        .background(GlanceTheme.colors.secondaryContainer)
                        .padding(horizontal = 10.dp, vertical = 4.dp)
                        .clickable(actionRunCallback<CycleNewsFilterAction>()),
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        filter ?: context.getString(R.string.news_filter_all),
                        maxLines = 1,
                        style = TextStyle(
                            color = GlanceTheme.colors.onSecondaryContainer,
                            fontSize = 12.sp,
                        ),
                    )
                }
                Spacer(GlanceModifier.width(8.dp))
            }

            // Refresh button
            Image(
                ImageProvider(R.drawable.ic_news_refresh),
                context.getString(R.string.news_refresh),
                colorFilter = ColorFilter.tint(GlanceTheme.colors.onSurfaceVariant),
                modifier = GlanceModifier
                    .size(22.dp)
                    .clickable(actionRunCallback<RefreshNewsAction>()),
            )
        }

        Spacer(GlanceModifier.height(6.dp))

        // Body: content based on state and layout
        when {
            snap == null -> {
                Text(
                    context.getString(R.string.news_loading),
                    style = TextStyle(
                        color = GlanceTheme.colors.onSurfaceVariant,
                        fontSize = 12.sp,
                    ),
                )
            }
            snap.noProfile -> {
                Text(
                    context.getString(R.string.news_no_profile),
                    maxLines = 3,
                    style = TextStyle(
                        color = GlanceTheme.colors.onSurfaceVariant,
                        fontSize = 12.sp,
                    ),
                )
            }
            NewsView.visible(snap, filter).isEmpty() -> {
                Text(
                    if (filter != null)
                        context.getString(R.string.news_empty_filter)
                    else
                        context.getString(R.string.news_empty),
                    maxLines = 3,
                    style = TextStyle(
                        color = GlanceTheme.colors.onSurfaceVariant,
                        fontSize = 12.sp,
                    ),
                )
            }
            layout == NewsLayout.SMALL -> {
                SmallLayout(context, snap, filter)
            }
            layout == NewsLayout.MEDIUM -> {
                MediumLayout(context, snap, filter, now)
            }
            layout == NewsLayout.LARGE -> {
                LargeLayout(context, snap, filter, thumbs, now)
            }
        }
    }
}

@Composable
private fun SmallLayout(
    context: Context,
    snap: NewsSnapshot,
    filter: String?,
) {
    Column(GlanceModifier.fillMaxWidth()) {
        NewsView.top(snap, filter, 3).forEach { story ->
            Text(
                story.title,
                maxLines = 2,
                style = TextStyle(
                    color = if (story.state == "read")
                        GlanceTheme.colors.onSurfaceVariant
                    else
                        GlanceTheme.colors.onSurface,
                    fontSize = 13.sp,
                ),
                modifier = GlanceModifier
                    .fillMaxWidth()
                    .padding(vertical = 3.dp)
                    .clickable(
                        actionStartActivity(
                            NewsOpenActivity.intent(context, story.id, story.url)
                        )
                    ),
            )
        }
    }
}

@Composable
private fun MediumLayout(
    context: Context,
    snap: NewsSnapshot,
    filter: String?,
    now: Long,
) {
    LazyColumn(GlanceModifier.fillMaxSize()) {
        items(
            NewsView.visible(snap, filter).take(NewsWidget.MAX_ROWS),
            itemId = { it.id },
        ) { story ->
            Column(
                GlanceModifier
                    .fillMaxWidth()
                    .padding(vertical = 5.dp)
                    .clickable(
                        actionStartActivity(
                            NewsOpenActivity.intent(context, story.id, story.url)
                        )
                    ),
            ) {
                Text(
                    story.title,
                    maxLines = 2,
                    style = TextStyle(
                        color = if (story.state == "read")
                            GlanceTheme.colors.onSurfaceVariant
                        else
                            GlanceTheme.colors.onSurface,
                        fontSize = 14.sp,
                    ),
                )
                val metaLine = listOf(
                    NewsView.source(story),
                    NewsView.ago(story.published, now),
                )
                    .filter { it.isNotBlank() }
                    .joinToString(" · ")
                if (metaLine.isNotBlank()) {
                    Text(
                        metaLine,
                        maxLines = 1,
                        style = TextStyle(
                            color = GlanceTheme.colors.onSurfaceVariant,
                            fontSize = 11.sp,
                        ),
                    )
                }
            }
        }
    }
}

@Composable
private fun LargeLayout(
    context: Context,
    snap: NewsSnapshot,
    filter: String?,
    thumbs: Map<Long, Bitmap>,
    now: Long,
) {
    val groups = NewsView.grouped(snap, filter)
    val trimmedGroups = trimGroupsToMaxRows(groups)

    LazyColumn(GlanceModifier.fillMaxSize()) {
        trimmedGroups.forEachIndexed { groupIndex, group ->
            item(itemId = -(groupIndex + 1).toLong()) {
                Text(
                    group.section.uppercase(),
                    style = TextStyle(
                        color = GlanceTheme.colors.primary,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Bold,
                    ),
                    modifier = GlanceModifier
                        .fillMaxWidth()
                        .padding(top = 8.dp, bottom = 2.dp),
                )
            }

            items(group.stories, itemId = { it.id }) { story ->
                LargeStoryRow(context, story, thumbs[story.id], now)
            }
        }
    }
}

/**
 * Trim groups to stop once MAX_ROWS stories are reached.
 */
private fun trimGroupsToMaxRows(groups: List<NewsView.NewsGroup>): List<NewsView.NewsGroup> {
    var count = 0
    val result = mutableListOf<NewsView.NewsGroup>()
    for (group in groups) {
        if (count >= NewsWidget.MAX_ROWS) break
        val remaining = NewsWidget.MAX_ROWS - count
        val trimmed = group.copy(stories = group.stories.take(remaining))
        result.add(trimmed)
        count += trimmed.stories.size
    }
    return result
}

@Composable
private fun LargeStoryRow(
    context: Context,
    story: NewsStory,
    thumb: Bitmap?,
    now: Long,
) {
    Row(
        GlanceModifier
            .fillMaxWidth()
            .padding(vertical = 6.dp)
            .clickable(
                actionStartActivity(
                    NewsOpenActivity.intent(context, story.id, story.url)
                )
            ),
        verticalAlignment = Alignment.Top,
    ) {
        // Optional thumbnail
        if (thumb != null) {
            Image(
                ImageProvider(thumb),
                contentDescription = null,
                contentScale = ContentScale.Crop,
                modifier = GlanceModifier
                    .size(56.dp)
                    .cornerRadius(10.dp),
            )
            Spacer(GlanceModifier.width(10.dp))
        }

        // Title, summary, meta, and actions
        Column(GlanceModifier.defaultWeight()) {
            Text(
                story.title,
                maxLines = 2,
                style = TextStyle(
                    color = if (story.state == "read")
                        GlanceTheme.colors.onSurfaceVariant
                    else
                        GlanceTheme.colors.onSurface,
                    fontSize = 14.sp,
                    fontWeight = if (story.state == "read")
                        FontWeight.Normal
                    else
                        FontWeight.Bold,
                ),
            )

            val summary = story.summary.ifBlank { story.why }
            if (summary.isNotBlank()) {
                Text(
                    summary,
                    maxLines = 1,
                    style = TextStyle(
                        color = GlanceTheme.colors.onSurfaceVariant,
                        fontSize = 12.sp,
                    ),
                )
            }

            val metaLine = listOf(
                NewsView.source(story),
                NewsView.ago(story.published, now),
            )
                .filter { it.isNotBlank() }
                .joinToString(" · ")
            if (metaLine.isNotBlank()) {
                Text(
                    metaLine,
                    maxLines = 1,
                    style = TextStyle(
                        color = GlanceTheme.colors.onSurfaceVariant,
                        fontSize = 11.sp,
                    ),
                )
            }

            // Feedback action buttons
            Spacer(GlanceModifier.height(4.dp))
            Row(GlanceModifier.fillMaxWidth()) {
                FeedbackButton(context, story.id, NewsAction.UP, "👍", story.feedback == "up")
                Spacer(GlanceModifier.width(6.dp))
                FeedbackButton(context, story.id, NewsAction.DOWN, "👎", story.feedback == "down")
                Spacer(GlanceModifier.width(6.dp))
                FeedbackButton(context, story.id, NewsAction.LESS, context.getString(R.string.news_less), false)
            }
        }
    }
}

@Composable
private fun FeedbackButton(
    context: Context,
    storyId: Long,
    action: NewsAction,
    label: String,
    isActive: Boolean,
) {
    val activeLabel = if (isActive && action == NewsAction.UP) "👍 ✓" else label
    Box(
        GlanceModifier
            .cornerRadius(12.dp)
            .background(GlanceTheme.colors.surfaceVariant)
            .padding(horizontal = 8.dp, vertical = 3.dp)
            .clickable(
                actionRunCallback<NewsFeedbackAction>(
                    actionParametersOf(
                        NEWS_ID to storyId,
                        NEWS_ACTION to action.wire,
                    )
                )
            ),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            activeLabel,
            maxLines = 1,
            style = TextStyle(
                color = GlanceTheme.colors.onSurfaceVariant,
                fontSize = 12.sp,
            ),
        )
    }
}
