package io.github.enricof64.eri.news

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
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
import androidx.glance.color.ColorProvider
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
import androidx.glance.text.FontFamily
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.compose.ui.graphics.Color
import io.github.enricof64.eri.R
import io.github.enricof64.eri.shared.news.NewsStory
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.withTimeoutOrNull
import java.time.LocalTime

/**
 * ERI News widget: responsive layout (2×2 SMALL, scrollable MEDIUM, full-page LARGE).
 * Dark and light themes via ColorProvider. Uses NewsDesign layout and token helpers.
 */
class NewsWidget : GlanceAppWidget() {
    // Exact: LocalSize is the widget's real size (Responsive would report the nearest
    // declared bucket, e.g. 250 dp on a full-width page), so the chip row uses the real width.
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val first = loadState(context)
        provideContent {
            // update()/updateAll() only recompose a running session: anything read before
            // provideContent stays frozen. Re-read the feed whenever reload() bumps the version.
            val version by reloads.collectAsState()
            val state by produceState(first, version) {
                if (version != first.version) value = loadState(context)
            }
            NewsContent(state.snap, state.filter, state.page, state.hero, state.thumbs)
        }
    }

    private class WidgetState(
        val version: Int,
        val snap: NewsSnapshot?,
        val filter: String?,
        val page: NewsDesign.Page?,
        val hero: Bitmap?,
        val thumbs: Map<Long, Bitmap>,
    )

    private suspend fun loadState(context: Context): WidgetState {
        val version = reloads.value
        val repo = newsRepository(context)
        val snap = withTimeoutOrNull(LOAD_TIMEOUT_MS) { repo.load() } ?: repo.cached()
        val filter = repo.filter()
        val page = snap?.let { NewsDesign.page(it, filter) }

        // Load wide thumbnail for featured story
        val hero = page?.featured?.let { NewsThumbs.loadWide(context, it.id) }

        // Load square thumbnails for rest stories (up to 24)
        val thumbs: Map<Long, Bitmap> = page?.rest
            ?.take(24)
            ?.mapNotNull { story ->
                NewsThumbs.load(context, story.id)?.let { bitmap ->
                    story.id to bitmap
                }
            }
            ?.toMap()
            .orEmpty()
        return WidgetState(version, snap, filter, page, hero, thumbs)
    }

    companion object {
        val SMALL = DpSize(110.dp, 110.dp)
        val MEDIUM = DpSize(NewsLayout.MEDIUM_W.dp, NewsLayout.MEDIUM_H.dp)
        val LARGE = DpSize(NewsLayout.LARGE_W.dp, NewsLayout.LARGE_H.dp)
        const val LOAD_TIMEOUT_MS = 15_000L
        const val MAX_ROWS = 60

        private val reloads = MutableStateFlow(0)

        /** Re-read feed and filter, then redraw every instance (running sessions included). */
        suspend fun reload(context: Context) {
            reloads.update { it + 1 }
            NewsWidget().updateAll(context)
        }
    }
}

// ── Helper: color provider from token picker ────────────────────────────────

private fun cp(pick: (NewsTokens) -> Long): androidx.glance.unit.ColorProvider =
    ColorProvider(day = Color(pick(NewsPalette.Light)), night = Color(pick(NewsPalette.Dark)))

class NewsWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = NewsWidget()
}

// ── ActionCallbacks ─────────────────────────────────────────────────────────

class RefreshNewsAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        withTimeoutOrNull(NewsWidget.LOAD_TIMEOUT_MS) {
            NewsWork.refreshNow(context, force = true, refreshServer = true)
        }
        NewsWidget.reload(context)
    }
}

private val NEWS_FILTER = ActionParameters.Key<String>("news_filter")

class SetNewsFilterAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val section = parameters[NEWS_FILTER]?.ifBlank { null }
        newsRepository(context).setFilter(section)
        NewsWidget.reload(context)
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
    page: NewsDesign.Page?,
    hero: Bitmap?,
    thumbs: Map<Long, Bitmap>,
) {
    val context = LocalContext.current
    val size = LocalSize.current
    val layout = NewsLayout.forSize(size.width.value, size.height.value)
    val now = System.currentTimeMillis()
    val nowLocal = LocalTime.now()

    Column(
        GlanceModifier
            .fillMaxSize()
            .background(cp { it.card })
            .cornerRadius(26.dp)
            .padding(horizontal = 16.dp, vertical = 16.dp)
    ) {
        // State: loading, no profile, empty
        when {
            snap == null -> {
                Text(
                    context.getString(R.string.news_loading),
                    maxLines = 3,
                    style = TextStyle(color = cp { it.text2 }, fontSize = 12.sp),
                )
            }
            snap.noProfile -> {
                Text(
                    context.getString(R.string.news_no_profile),
                    maxLines = 3,
                    style = TextStyle(color = cp { it.text2 }, fontSize = 12.sp),
                )
            }
            page?.featured == null && !(filter != null && layout == NewsLayout.LARGE) -> {
                Text(
                    if (filter != null)
                        context.getString(R.string.news_empty_filter)
                    else
                        context.getString(R.string.news_empty),
                    maxLines = 3,
                    style = TextStyle(color = cp { it.text2 }, fontSize = 12.sp),
                )
            }
            layout == NewsLayout.SMALL -> {
                SmallLayout(context, snap, page, nowLocal)
            }
            layout == NewsLayout.MEDIUM -> {
                MediumLayout(context, snap, page, hero, nowLocal, now)
            }
            layout == NewsLayout.LARGE -> {
                LargeLayout(context, snap, page, hero, thumbs, filter, nowLocal, now)
            }
        }
    }
}

@Composable
private fun SmallLayout(
    context: Context,
    snap: NewsSnapshot,
    page: NewsDesign.Page?,
    now: LocalTime,
) {
    if (page?.featured == null) return

    val intent = NewsOpenActivity.intent(context, page.featured.id, page.featured.url)
    Column(
        GlanceModifier
            .fillMaxSize()
            .clickable(actionStartActivity(intent))
    ) {
        Row(
            GlanceModifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Image(
                ImageProvider(R.drawable.ic_news_orb),
                contentDescription = "ERI",
                modifier = GlanceModifier.size(22.dp),
            )
            Spacer(GlanceModifier.width(8.dp))
            Text(
                NewsDesign.smallHeader(snap),
                style = TextStyle(color = cp { it.text2 }, fontSize = 12.sp, fontWeight = FontWeight.Bold),
            )
        }
        Spacer(GlanceModifier.height(8.dp))

        Text(
            page.featured.title,
            maxLines = 3,
            style = TextStyle(
                color = cp { it.text },
                fontSize = 16.sp,
                fontWeight = FontWeight.Bold,
                fontFamily = FontFamily.Serif,
            ),
        )
        Spacer(GlanceModifier.defaultWeight())

        page.rest.take(2).forEach { story ->
            Text(
                "+ ${story.title}",
                maxLines = 1,
                style = TextStyle(color = cp { it.summary }, fontSize = 12.sp),
            )
        }
    }
}

@Composable
private fun MediumLayout(
    context: Context,
    snap: NewsSnapshot,
    page: NewsDesign.Page?,
    hero: Bitmap?,
    now: LocalTime,
    nowMs: Long,
) {
    if (page == null) return

    Column(GlanceModifier.fillMaxSize()) {
        Row(
            GlanceModifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Image(
                ImageProvider(R.drawable.ic_news_orb),
                contentDescription = "ERI",
                modifier = GlanceModifier.size(28.dp),
            )
            Spacer(GlanceModifier.width(10.dp))
            Column(GlanceModifier.defaultWeight()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        "ERI News",
                        style = TextStyle(color = cp { it.text }, fontSize = 15.sp, fontWeight = FontWeight.Bold),
                    )
                    NewsDesign.editionShort(NewsView.edition(snap.editions, now))?.let { ed ->
                        Text(
                            " · $ed",
                            style = TextStyle(color = cp { it.text2 }, fontSize = 12.sp),
                        )
                    }
                }
            }
            Spacer(GlanceModifier.defaultWeight())
            Box(
                GlanceModifier
                    .size(44.dp)
                    .cornerRadius(22.dp)
                    .background(cp { it.buttonBg })
                    .clickable(actionRunCallback<RefreshNewsAction>()),
                contentAlignment = Alignment.Center,
            ) {
                Image(
                    ImageProvider(R.drawable.ic_news_refresh),
                    contentDescription = context.getString(R.string.news_refresh),
                    colorFilter = ColorFilter.tint(cp { it.buttonIcon }),
                    modifier = GlanceModifier.size(20.dp),
                )
            }
        }
        Spacer(GlanceModifier.height(12.dp))

        LazyColumn(GlanceModifier.fillMaxSize()) {
            page.featured?.let { featured ->
                item {
                    Row(
                        GlanceModifier
                            .fillMaxWidth()
                            .clickable(actionStartActivity(
                                NewsOpenActivity.intent(context, featured.id, featured.url)
                            )),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        if (hero != null) {
                            Image(
                                ImageProvider(hero),
                                contentDescription = null,
                                contentScale = ContentScale.Crop,
                                modifier = GlanceModifier.size(110.dp).cornerRadius(16.dp),
                            )
                        } else {
                            Box(
                                GlanceModifier
                                    .size(110.dp)
                                    .cornerRadius(16.dp)
                                    .background(ImageProvider(R.drawable.news_placeholder)),
                            ) {}
                        }
                        Spacer(GlanceModifier.width(12.dp))
                        Column(GlanceModifier.defaultWeight()) {
                            Text(
                                "IN PRIMO PIANO",
                                style = TextStyle(color = cp { it.accent }, fontSize = 11.sp, fontWeight = FontWeight.Bold),
                            )
                            Text(
                                featured.title,
                                maxLines = 3,
                                style = TextStyle(
                                    color = cp { it.text },
                                    fontSize = 18.sp,
                                    fontWeight = FontWeight.Bold,
                                    fontFamily = FontFamily.Serif,
                                ),
                            )
                            Text(
                                NewsDesign.meta(featured, nowMs),
                                maxLines = 1,
                                style = TextStyle(color = cp { it.text3 }, fontSize = 12.sp),
                            )
                        }
                    }
                }
            }

            items(page.rest, itemId = { it.id }) { story ->
                Row(
                    GlanceModifier
                        .fillMaxWidth()
                        .padding(vertical = 11.dp)
                        .clickable(actionStartActivity(
                            NewsOpenActivity.intent(context, story.id, story.url)
                        )),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(GlanceModifier.defaultWeight()) {
                        Text(
                            story.title,
                            maxLines = 2,
                            style = TextStyle(
                                color = cp { it.text },
                                fontSize = 14.sp,
                                fontWeight = FontWeight.Bold,
                            ),
                        )
                    }
                    Spacer(GlanceModifier.width(10.dp))
                    Text(
                        NewsView.ago(story.published, nowMs),
                        maxLines = 1,
                        style = TextStyle(color = cp { it.text3 }, fontSize = 12.sp),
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
    page: NewsDesign.Page?,
    hero: Bitmap?,
    thumbs: Map<Long, Bitmap>,
    filter: String?,
    now: LocalTime,
    nowMs: Long,
) {
    if (page == null) return

    Column(GlanceModifier.fillMaxSize()) {
        // Header
        Row(
            GlanceModifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Image(
                ImageProvider(R.drawable.ic_news_orb),
                contentDescription = "ERI",
                modifier = GlanceModifier.size(36.dp),
            )
            Spacer(GlanceModifier.width(12.dp))
            Column(GlanceModifier.defaultWeight()) {
                Text(
                    "ERI News",
                    style = TextStyle(color = cp { it.text }, fontSize = 17.sp, fontWeight = FontWeight.Bold),
                )
                Text(
                    NewsDesign.subtitle(snap, now, nowMs),
                    maxLines = 1,
                    style = TextStyle(color = cp { it.text2 }, fontSize = 12.sp),
                )
            }
            Spacer(GlanceModifier.width(12.dp))
            Box(
                GlanceModifier
                    .size(44.dp)
                    .cornerRadius(22.dp)
                    .background(cp { it.buttonBg })
                    .clickable(actionRunCallback<RefreshNewsAction>()),
                contentAlignment = Alignment.Center,
            ) {
                Image(
                    ImageProvider(R.drawable.ic_news_refresh),
                    contentDescription = context.getString(R.string.news_refresh),
                    colorFilter = ColorFilter.tint(cp { it.buttonIcon }),
                    modifier = GlanceModifier.size(20.dp),
                )
            }
        }
        Spacer(GlanceModifier.height(14.dp))

        LazyColumn(GlanceModifier.fillMaxSize()) {
            // Chips rows
            item {
                val choices = NewsView.filterChoices(snap)
                val rows = NewsDesign.chipRows(
                    choices,
                    selected = filter,
                    widthDp = LocalSize.current.width.value - 32f,
                    forYouLabel = context.getString(R.string.news_for_you),
                    moreLabel = context.getString(R.string.news_more_sections),
                    maxRows = 1,
                    maxPerRow = 8,
                )
                Column(GlanceModifier.fillMaxWidth().padding(bottom = 12.dp)) {
                    rows.rows.forEach { row ->
                        Row(GlanceModifier.fillMaxWidth()) {
                            row.forEachIndexed { i, chip ->
                                if (i > 0) Spacer(GlanceModifier.width(8.dp))
                                val isSelected = when (chip) {
                                    NewsDesign.FOR_YOU_CHIP -> filter == null
                                    NewsDesign.MORE_CHIP -> false
                                    else -> chip.equals(filter, ignoreCase = true)
                                }
                                val label = when (chip) {
                                    NewsDesign.FOR_YOU_CHIP -> context.getString(R.string.news_for_you)
                                    NewsDesign.MORE_CHIP -> context.getString(R.string.news_more_sections)
                                    else -> chip
                                }
                                Box(
                                    GlanceModifier
                                        .height(32.dp)
                                        .cornerRadius(16.dp)
                                        .background(if (isSelected) cp { it.chipSelectedBg } else cp { it.buttonBg })
                                        .padding(horizontal = 12.dp)
                                        .clickable(
                                            if (chip == NewsDesign.MORE_CHIP) {
                                                actionStartActivity(NewsSectionPickerActivity.intent(context))
                                            } else {
                                                actionRunCallback<SetNewsFilterAction>(
                                                    actionParametersOf(NEWS_FILTER to (if (chip == NewsDesign.FOR_YOU_CHIP) "" else chip))
                                                )
                                            }
                                        ),
                                    contentAlignment = Alignment.Center,
                                ) {
                                    Text(
                                        label,
                                        maxLines = 1,
                                        style = TextStyle(
                                            color = if (isSelected) cp { it.chipSelectedText } else cp { it.chipText },
                                            fontSize = 13.sp,
                                            fontWeight = if (isSelected) FontWeight.Bold else FontWeight.Medium,
                                        ),
                                    )
                                }
                            }
                        }
                        if (row != rows.rows.last()) Spacer(GlanceModifier.height(8.dp))
                    }
                }
            }

            if (page.featured == null) {
                item {
                    Text(
                        context.getString(R.string.news_empty_filter),
                        maxLines = 3,
                        style = TextStyle(color = cp { it.text2 }, fontSize = 12.sp),
                    )
                }
            }

            // Compute topic labels
            val topicLabels = page?.let { p ->
                NewsDesign.topicLabels(snap, filter, listOfNotNull(p.featured) + p.rest)
            } ?: emptyList()

            // Featured card
            page.featured?.let { featured ->
                item {
                  Column(GlanceModifier.fillMaxWidth().padding(bottom = 12.dp)) {
                    Column(
                        GlanceModifier
                            .fillMaxWidth()
                            .cornerRadius(20.dp)
                            .background(cp { it.featured })
                            .clickable(actionStartActivity(
                                NewsOpenActivity.intent(context, featured.id, featured.url)
                            ))
                    ) {
                        Box(
                            GlanceModifier
                                .fillMaxWidth()
                                .height(minOf(168f, LocalSize.current.width.value * 0.42f).dp)
                                .cornerRadius(20.dp),
                            contentAlignment = Alignment.BottomStart,
                        ) {
                            if (hero != null) {
                                Image(
                                    ImageProvider(hero),
                                    contentDescription = null,
                                    contentScale = ContentScale.Crop,
                                    modifier = GlanceModifier.fillMaxSize(),
                                )
                            } else {
                                Box(
                                    GlanceModifier
                                        .fillMaxSize()
                                        .background(ImageProvider(R.drawable.news_placeholder)),
                                ) {}
                            }
                        }

                        Column(GlanceModifier.padding(horizontal = 14.dp, vertical = 12.dp)) {
                            val topicLabel = topicLabels.firstOrNull()
                            if (topicLabel != null) {
                                Text(
                                    topicLabel,
                                    style = TextStyle(color = cp { it.accent }, fontSize = 11.sp, fontWeight = FontWeight.Bold),
                                )
                            }
                            val sectionLabel = if (filter == null && featured.section.isNotBlank())
                                "${featured.section.uppercase()} · IN PRIMO PIANO"
                            else
                                "IN PRIMO PIANO"
                            Text(
                                sectionLabel,
                                style = TextStyle(color = cp { it.accent }, fontSize = 11.sp, fontWeight = FontWeight.Bold),
                            )
                            Text(
                                featured.title,
                                maxLines = 3,
                                style = TextStyle(
                                    color = cp { it.text },
                                    fontSize = 21.sp,
                                    fontWeight = FontWeight.Bold,
                                    fontFamily = FontFamily.Serif,
                                ),
                            )
                            val summary = featured.summary.ifBlank { featured.why }
                            if (summary.isNotBlank()) {
                                Text(
                                    summary,
                                    maxLines = 1,
                                    style = TextStyle(color = cp { it.summary }, fontSize = 13.sp),
                                )
                            }
                            Row(
                                GlanceModifier.fillMaxWidth(),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                val feed = featured.sources.firstOrNull { it.feed.isNotBlank() }?.feed.orEmpty()
                                if (feed.isNotBlank()) {
                                    Box(
                                        GlanceModifier
                                            .size(16.dp)
                                            .cornerRadius(4.dp)
                                            .background(cp { it.badgeBg }),
                                        contentAlignment = Alignment.Center,
                                    ) {
                                        Text(
                                            NewsDesign.badge(feed),
                                            style = TextStyle(color = cp { it.badgeText }, fontSize = 9.sp, fontWeight = FontWeight.Bold),
                                        )
                                    }
                                    Spacer(GlanceModifier.width(6.dp))
                                }
                                Text(
                                    NewsDesign.meta(featured, nowMs),
                                    maxLines = 1,
                                    style = TextStyle(color = cp { it.text3 }, fontSize = 12.sp),
                                    modifier = GlanceModifier.defaultWeight(),
                                )
                                Box(
                                    GlanceModifier
                                        .size(32.dp)
                                        .clickable(actionStartActivity(
                                            NewsItemActionsActivity.intent(context, featured.id, featured.title, featured.url)
                                        )),
                                    contentAlignment = Alignment.Center,
                                ) {
                                    Image(
                                        ImageProvider(R.drawable.ic_news_more),
                                        contentDescription = context.getString(R.string.news_more_actions),
                                        colorFilter = ColorFilter.tint(cp { it.text3 }),
                                        modifier = GlanceModifier.size(18.dp),
                                    )
                                }
                            }
                        }
                    }
                  }
                }
            }

            // List items
            val rest = page.rest.take(NewsWidget.MAX_ROWS)
            val sectionLabels = NewsDesign.sectionLabels(page.featured, rest, filter).zip(rest).associate { (l, st) -> st.id to l }
            items(rest, itemId = { it.id }) { story ->
                val sectionLabel = sectionLabels[story.id]
                val restIndex = page.rest.indexOf(story)
                val topicLabel = if (restIndex >= 0 && topicLabels.size > restIndex + 1) topicLabels[restIndex + 1] else null

                Column(
                    GlanceModifier
                        .fillMaxWidth()
                        .clickable(actionStartActivity(
                            NewsOpenActivity.intent(context, story.id, story.url)
                        ))
                ) {
                    Box(
                        GlanceModifier
                            .fillMaxWidth()
                            .height(1.dp)
                            .background(cp { it.divider }),
                    ) {}
                    Row(
                        GlanceModifier
                            .fillMaxWidth()
                            .padding(vertical = 12.dp),
                        verticalAlignment = Alignment.Top,
                    ) {
                        Column(GlanceModifier.defaultWeight()) {
                            topicLabel?.let {
                                Text(
                                    it,
                                    style = TextStyle(
                                        color = cp { it.accent },
                                        fontSize = 11.sp,
                                        fontWeight = FontWeight.Bold,
                                    ),
                                )
                            }
                            sectionLabel?.let {
                                Text(
                                    it,
                                    style = TextStyle(
                                        color = cp { tokens -> tokens.tones[NewsDesign.sectionTone(story.section)] },
                                        fontSize = 11.sp,
                                        fontWeight = FontWeight.Bold,
                                    ),
                                )
                            }
                            Text(
                                story.title,
                                maxLines = 2,
                                style = TextStyle(
                                    color = if (story.state == "read") cp { it.text3 } else cp { it.text },
                                    fontSize = 15.sp,
                                    fontWeight = FontWeight.Bold,
                                ),
                            )
                            Row(
                                GlanceModifier.fillMaxWidth(),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Text(
                                    NewsDesign.meta(story, nowMs),
                                    maxLines = 1,
                                    style = TextStyle(color = cp { it.text3 }, fontSize = 12.sp),
                                    modifier = GlanceModifier.defaultWeight(),
                                )
                                Box(
                                    GlanceModifier
                                        .size(32.dp)
                                        .clickable(actionStartActivity(
                                            NewsItemActionsActivity.intent(context, story.id, story.title, story.url)
                                        )),
                                    contentAlignment = Alignment.Center,
                                ) {
                                    Image(
                                        ImageProvider(R.drawable.ic_news_more),
                                        contentDescription = context.getString(R.string.news_more_actions),
                                        colorFilter = ColorFilter.tint(cp { it.text3 }),
                                        modifier = GlanceModifier.size(18.dp),
                                    )
                                }
                            }
                        }
                        Spacer(GlanceModifier.width(12.dp))
                        thumbs[story.id]?.let { bitmap ->
                            Image(
                                ImageProvider(bitmap),
                                contentDescription = null,
                                contentScale = ContentScale.Crop,
                                modifier = GlanceModifier
                                    .size(72.dp)
                                    .cornerRadius(14.dp),
                            )
                        } ?: run {
                            Box(
                                GlanceModifier
                                    .size(72.dp)
                                    .cornerRadius(14.dp)
                                    .background(ImageProvider(R.drawable.news_placeholder)),
                            ) {}
                        }
                    }
                }
            }

            // Footer
            NewsDesign.footer(snap, now)?.let { footerText ->
                item {
                  Column(GlanceModifier.fillMaxWidth().padding(top = 10.dp)) {
                    Row(
                        GlanceModifier
                            .fillMaxWidth()
                            .cornerRadius(18.dp)
                            .background(cp { it.footerBg })
                            .padding(horizontal = 12.dp, vertical = 10.dp)
                            .clickable(actionRunCallback<OpenEditionAction>()),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Image(
                            ImageProvider(R.drawable.ic_news_orb),
                            contentDescription = null,
                            modifier = GlanceModifier.size(22.dp),
                        )
                        Spacer(GlanceModifier.width(10.dp))
                        Text(
                            footerText,
                            maxLines = 2,
                            style = TextStyle(color = cp { it.footerText }, fontSize = 13.sp),
                            modifier = GlanceModifier.defaultWeight(),
                        )
                        Spacer(GlanceModifier.width(10.dp))
                        Box(
                            GlanceModifier
                                .height(36.dp)
                                .cornerRadius(18.dp)
                                .background(cp { it.chipSelectedBg })
                                .padding(horizontal = 14.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                context.getString(R.string.news_read),
                                style = TextStyle(color = cp { it.chipSelectedText }, fontSize = 13.sp, fontWeight = FontWeight.Bold),
                            )
                        }
                    }
                  }
                }
            }
        }
    }
}
