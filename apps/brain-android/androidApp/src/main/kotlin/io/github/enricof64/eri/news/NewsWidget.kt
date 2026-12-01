// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.news

import io.github.enricof64.eri.brainshell.briefing.BriefingSnapshot
import io.github.enricof64.eri.brainshell.briefing.BriefingView
import io.github.enricof64.eri.brainshell.briefing.WidgetView
import io.github.enricof64.eri.brainshell.news.NewsDesign
import io.github.enricof64.eri.brainshell.news.NewsPalette
import io.github.enricof64.eri.brainshell.news.NewsTokens

import kotlinx.datetime.toKotlinLocalTime

import io.github.enricof64.eri.brainshell.news.NewsSnapshot
import io.github.enricof64.eri.brainshell.news.NewsView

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
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.lazy.LazyColumn
import androidx.glance.appwidget.lazy.LazyListScope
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
import androidx.glance.layout.fillMaxHeight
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
 * «ERI Brain» widget (SPEC §177): the person's home page, from 2×2 to a full
 * page. Full page: «Briefing» (today's agenda, live), «La mia newsletter»
 * (the latest ERI News edition), then the stories with the section chips;
 * two columns when wide (a Fold unfolded). Compact sizes show one view at a
 * time (Briefing or news, switch in the header; the Briefing first in the
 * morning). Dark and light themes via ColorProvider.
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
            BrainContent(state)
        }
    }

    internal class WidgetState(
        val version: Int,
        val snap: NewsSnapshot?,
        val filter: String?,
        val page: NewsDesign.Page?,
        val hero: Bitmap?,
        val thumbs: Map<Long, Bitmap>,
        val brief: BriefingSnapshot?,
        val view: WidgetView,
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

        // The Briefing: the cache while fresh, else one small request
        val briefs = briefingRepository(context)
        val brief = withTimeoutOrNull(LOAD_TIMEOUT_MS) { briefs.load() } ?: briefs.cached()
        brief?.let { briefs.needsRedraw(it) } // what is drawn now
        return WidgetState(version, snap, filter, page, hero, thumbs, brief, widgetViews(context).effective())
    }

    companion object {
        val SMALL = DpSize(110.dp, 110.dp)
        val MEDIUM = DpSize(NewsLayout.MEDIUM_W.dp, NewsLayout.MEDIUM_H.dp)
        val LARGE = DpSize(NewsLayout.LARGE_W.dp, NewsLayout.LARGE_H.dp)
        const val LOAD_TIMEOUT_MS = 15_000L
        const val MAX_ROWS = 60
        /** From this width the full page has two columns (Briefing | news). */
        const val TWO_COLUMNS_W = 560f

        private val reloads = MutableStateFlow(0)

        /** Re-read feed, filter and Briefing, then redraw every instance (running sessions included). */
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


class OpenEditionAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val conversationId = newsRepository(context).cached()?.conversationId
        NewsActions.openEdition(context, conversationId)
    }
}

// ── Widget Content ──────────────────────────────────────────────────────────

@Composable
internal fun BrainContent(st: NewsWidget.WidgetState) {
    val context = LocalContext.current
    val size = LocalSize.current
    val layout = NewsLayout.forSize(size.width.value, size.height.value)
    val nowMs = System.currentTimeMillis()
    val nowLocal = LocalTime.now()

    Column(
        GlanceModifier
            .fillMaxSize()
            .background(cp { it.card })
            .cornerRadius(26.dp)
            .padding(horizontal = 16.dp, vertical = 16.dp)
    ) {
        when (layout) {
            NewsLayout.SMALL -> when {
                st.view == WidgetView.BRIEFING && st.brief?.day != null -> SmallBriefing(context, st.brief, nowMs)
                else -> NewsState(context, st.snap, st.page, st.filter, layout) { SmallLayout(context, it, st.page, nowLocal) }
            }
            NewsLayout.MEDIUM -> MediumLayout(context, st, nowLocal, nowMs)
            NewsLayout.LARGE -> LargeLayout(context, st, nowLocal, nowMs)
        }
    }
}

/** The news states (loading, no profile, empty) or [content]. */
@Composable
private fun NewsState(
    context: Context,
    snap: NewsSnapshot?,
    page: NewsDesign.Page?,
    filter: String?,
    layout: NewsLayout,
    content: @Composable (NewsSnapshot) -> Unit,
) {
    val msg = newsMessage(context, snap, page, filter, layout)
    if (msg != null || snap == null) {
        Text(msg.orEmpty(), maxLines = 3, style = TextStyle(color = cp { it.text2 }, fontSize = 12.sp))
    } else {
        content(snap)
    }
}

private fun newsMessage(context: Context, snap: NewsSnapshot?, page: NewsDesign.Page?, filter: String?, layout: NewsLayout): String? = when {
    snap == null -> context.getString(R.string.news_loading)
    snap.noProfile -> context.getString(R.string.news_no_profile)
    page?.featured == null && !(filter != null && layout == NewsLayout.LARGE) ->
        context.getString(if (filter != null) R.string.news_empty_filter else R.string.news_empty)
    else -> null
}

@Composable
private fun Header(context: Context, subtitle: String?, orb: Int, titleSp: Int, switch: WidgetView?) {
    Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Image(ImageProvider(R.drawable.ic_news_orb), contentDescription = "ERI", modifier = GlanceModifier.size(orb.dp))
        Spacer(GlanceModifier.width(10.dp))
        Column(GlanceModifier.defaultWeight()) {
            Text(context.getString(R.string.news_widget_label),
                style = TextStyle(color = cp { it.text }, fontSize = titleSp.sp, fontWeight = FontWeight.Bold))
            subtitle?.takeIf { it.isNotBlank() }?.let {
                Text(it, maxLines = 1, style = TextStyle(color = cp { c -> c.text2 }, fontSize = 12.sp))
            }
        }
        if (switch != null) {
            Spacer(GlanceModifier.width(8.dp))
            ViewSwitch(context, switch)
        }
        Spacer(GlanceModifier.width(8.dp))
        Box(
            GlanceModifier
                .size(40.dp)
                .cornerRadius(20.dp)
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
}

@Composable
private fun MediumLayout(context: Context, st: NewsWidget.WidgetState, now: LocalTime, nowMs: Long) {
    Column(GlanceModifier.fillMaxSize()) {
        val sub = if (st.view == WidgetView.BRIEFING) st.brief?.day?.let { BriefingView.dateTitle(it.date) }
        else st.snap?.let { s -> NewsText.editionShort(NewsView.edition(s.editions, now.toKotlinLocalTime())) }
        Header(context, sub, orb = 28, titleSp = 15, switch = st.view)
        Spacer(GlanceModifier.height(10.dp))
        if (st.view == WidgetView.BRIEFING) {
            LazyColumn(GlanceModifier.fillMaxSize()) {
                briefingItems(context, st.brief, nowMs, compact = true)
            }
        } else {
            NewsState(context, st.snap, st.page, st.filter, NewsLayout.MEDIUM) {
                val page = st.page ?: return@NewsState
                val hero = st.hero
                LazyColumn(GlanceModifier.fillMaxSize()) {
                    mediumNewsItems(context, page, hero, nowMs)
                }
            }
        }
    }
}

private fun LazyListScope.mediumNewsItems(context: Context, page: NewsDesign.Page, hero: Bitmap?, nowMs: Long) {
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
                        NewsText.meta(featured, nowMs),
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
                NewsText.ago(story.published, nowMs),
                maxLines = 1,
                style = TextStyle(color = cp { it.text3 }, fontSize = 12.sp),
            )
        }
    }
}

@Composable
private fun LargeLayout(context: Context, st: NewsWidget.WidgetState, now: LocalTime, nowMs: Long) {
    val width = LocalSize.current.width.value
    val twoColumns = width >= NewsWidget.TWO_COLUMNS_W
    val today = st.brief?.day?.date ?: java.time.LocalDate.now().toString()
    val subtitle = listOfNotNull(
        st.brief?.day?.let { BriefingView.dateTitle(it.date) },
        st.snap?.let { NewsText.updatedAgo(it.updatedAt, nowMs) }?.takeIf { it.isNotBlank() },
        if (st.snap?.failed == true || st.brief?.failed == true) "offline" else null,
    ).joinToString(" · ")
    val snap = st.snap
    val edition = snap?.lastEdition
    val footer = snap?.let { NewsText.footer(it, now) }

    Column(GlanceModifier.fillMaxSize()) {
        Header(context, subtitle, orb = 36, titleSp = 17, switch = null)
        Spacer(GlanceModifier.height(14.dp))
        if (twoColumns) {
            Row(GlanceModifier.fillMaxSize()) {
                LazyColumn(GlanceModifier.defaultWeight().fillMaxHeight()) {
                    briefingItems(context, st.brief, nowMs, compact = false)
                    newsletterItem(context, edition, footer, snap?.conversationId, today, maxPoints = 5)
                }
                Spacer(GlanceModifier.width(16.dp))
                Column(GlanceModifier.defaultWeight().fillMaxHeight()) {
                    // Chips OUTSIDE the LazyColumn here: plain clicks, and the row stays while scrolling.
                    if (snap != null && !snap.noProfile) NewsChips(context, snap, st.filter, (width - 48f) / 2f)
                    LazyColumn(GlanceModifier.fillMaxSize()) {
                        largeNews(context, st, nowMs)
                    }
                }
            }
        } else {
            LazyColumn(GlanceModifier.fillMaxSize()) {
                briefingItems(context, st.brief, nowMs, compact = false)
                newsletterItem(context, edition, footer, snap?.conversationId, today, maxPoints = 4)
                if (snap != null && !snap.noProfile) {
                    item {
                        Column(GlanceModifier.fillMaxWidth().padding(top = 14.dp)) {
                            Text(context.getString(R.string.news_tab).uppercase(),
                                style = TextStyle(color = cp { it.accent }, fontSize = 11.sp, fontWeight = FontWeight.Bold))
                            Spacer(GlanceModifier.height(8.dp))
                            // Chips call an activity (as the stories do): those taps reach it from a list.
                            NewsChips(context, snap, st.filter, width - 32f)
                        }
                    }
                }
                largeNews(context, st, nowMs)
            }
        }
    }
}

/** The section chips («Per te · Italia · … · Altre ▾»), each tap through [NewsSectionPickerActivity]. */
@Composable
private fun NewsChips(context: Context, snap: NewsSnapshot, filter: String?, widthDp: Float) {
    val rows = NewsText.chipRows(
        NewsView.filterChoices(snap),
        selected = filter,
        widthDp = widthDp,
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
                        NewsText.FOR_YOU_CHIP -> filter == null
                        NewsText.MORE_CHIP -> false
                        else -> chip.equals(filter, ignoreCase = true)
                    }
                    val label = when (chip) {
                        NewsText.FOR_YOU_CHIP -> context.getString(R.string.news_for_you)
                        NewsText.MORE_CHIP -> context.getString(R.string.news_more_sections)
                        else -> chip
                    }
                    Box(
                        GlanceModifier
                            .height(32.dp)
                            .cornerRadius(16.dp)
                            .background(if (isSelected) cp { it.chipSelectedBg } else cp { it.buttonBg })
                            .padding(horizontal = 12.dp)
                            .clickable(
                                if (chip == NewsText.MORE_CHIP) {
                                    actionStartActivity(NewsSectionPickerActivity.intent(context))
                                } else {
                                    actionStartActivity(NewsSectionPickerActivity.applyIntent(context, if (chip == NewsText.FOR_YOU_CHIP) "" else chip))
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

/** The stories of the full page: featured card and list (same look as before). */
private fun LazyListScope.largeNews(context: Context, st: NewsWidget.WidgetState, nowMs: Long) {
    val snap = st.snap
    val msg = newsMessage(context, snap, st.page, st.filter, NewsLayout.LARGE)
    val page = st.page
    if (msg != null || snap == null || page == null) {
        item { Text(msg.orEmpty(), maxLines = 3, style = TextStyle(color = cp { it.text2 }, fontSize = 12.sp)) }
        return
    }
    val filter = st.filter
    val hero = st.hero
    val thumbs = st.thumbs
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
    val topicLabels = NewsDesign.topicLabels(snap, filter, listOfNotNull(page.featured) + page.rest)
        .map { l -> l?.let { it.topic?.uppercase() ?: "ALTRO IN ${filter?.uppercase()}" } }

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
                            NewsText.meta(featured, nowMs),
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
                            NewsText.meta(story, nowMs),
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

}

@Composable
private fun SmallLayout(
    context: Context,
    snap: NewsSnapshot,
    page: NewsDesign.Page?,
    now: LocalTime,
) {
    val featured = page?.featured ?: return

    val intent = NewsOpenActivity.intent(context, featured.id, featured.url)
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
                NewsText.smallHeader(snap),
                style = TextStyle(color = cp { it.text2 }, fontSize = 12.sp, fontWeight = FontWeight.Bold),
            )
        }
        Spacer(GlanceModifier.height(8.dp))

        Text(
            featured.title,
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

