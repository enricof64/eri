package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.MoreHoriz
import androidx.compose.material.icons.rounded.ThumbDown
import androidx.compose.material.icons.rounded.ThumbUp
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.runtime.produceState
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.Alignment
import io.github.enricof64.eri.shared.news.NewsLastEdition
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.news_dislike
import io.github.enricof64.eri.brainshell.resources.news_edition_evening
import io.github.enricof64.eri.brainshell.resources.news_edition_last
import io.github.enricof64.eri.brainshell.resources.news_edition_morning
import io.github.enricof64.eri.brainshell.resources.news_featured
import io.github.enricof64.eri.brainshell.resources.news_feedback_failed
import io.github.enricof64.eri.brainshell.resources.news_less
import io.github.enricof64.eri.brainshell.resources.news_like
import io.github.enricof64.eri.brainshell.resources.news_more_actions
import io.github.enricof64.eri.brainshell.resources.news_msg_down
import io.github.enricof64.eri.brainshell.resources.news_msg_less
import io.github.enricof64.eri.brainshell.resources.news_msg_up
import io.github.enricof64.eri.brainshell.resources.news_newsletter_hint
import io.github.enricof64.eri.brainshell.resources.news_open
import io.github.enricof64.eri.brainshell.resources.sec_news_all
import io.github.enricof64.eri.brainshell.resources.sec_news_empty
import io.github.enricof64.eri.brainshell.resources.sec_news_title
import io.github.enricof64.eri.shared.news.NewsPage
import io.github.enricof64.eri.shared.news.NewsStory
import io.github.enricof64.eri.ui.components.BrainListRow
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/** What the News list shows and what a tap does (SPEC §472); pure, tested in `NewsRulesTest`. */
object NewsRules {
    /** The sections to choose from: the person's priority ones first, then the others in the server's order. */
    fun sections(page: NewsPage): List<String> {
        val all = (page.sections + page.stories.map { it.section }).filter { it.isNotBlank() }.distinct()
        return page.prioritySections.filter { it in all } + all.filter { it !in page.prioritySections }
    }

    /** The stories of [section] (null = all); priority ones first, then by the server's rank, highest first. */
    fun stories(page: NewsPage, section: String?): List<NewsStory> =
        page.stories.filter { section == null || it.section == section }
            .sortedWith(compareByDescending<NewsStory> { it.priority }.thenByDescending { it.rank })

    /** The address a tap opens: the story's own, else its first source's; only http(s). */
    fun link(s: NewsStory): String? =
        (listOf(s.url) + s.sources.map { it.url }).firstOrNull { it.startsWith("https://") || it.startsWith("http://") }

    /** «Section · feed»; the first source's feed name is the publisher. */
    fun meta(s: NewsStory): String = listOfNotNull(s.section.takeIf { it.isNotBlank() }, s.sources.firstOrNull()?.feed?.takeIf { it.isNotBlank() }).joinToString(" · ")

    /** SPEC §501: the story has an image the server can serve (`image_url` set), so a thumbnail is asked for. */
    fun hasImage(s: NewsStory): Boolean = !s.imageUrl.isNullOrBlank()

    /** SPEC §501: the stories as the list shows them; the first one with an image is the wide «top story» card. */
    fun featured(shown: List<NewsStory>): NewsStory? = shown.firstOrNull()?.takeIf { hasImage(it) }

    /**
     * What a feedback does to the list at once, as Android's `NewsView.applyAction`: read marks it read, up sets the thumb,
     * down and «less like this» take the story out. The server hears about it right after.
     */
    fun apply(page: NewsPage, id: Long, action: NewsAction): NewsPage = page.copy(
        stories = when (action) {
            NewsAction.READ -> page.stories.map { if (it.id == id) it.copy(state = "read") else it }
            NewsAction.UP -> page.stories.map { if (it.id == id) it.copy(feedback = "up") else it }
            NewsAction.DOWN, NewsAction.LESS -> page.stories.filter { it.id != id }
        },
    )

    /** «Morning edition» key of the newsletter (`morning`/`evening`), or null for any other edition. */
    fun editionKey(edition: String): String? = edition.takeIf { it == "morning" || it == "evening" }
}

/** A story's feedback and what the server is told (`wire`); the same four as Android's `NewsAction`. */
enum class NewsAction(val wire: String) { READ("read"), UP("up"), DOWN("down"), LESS("less") }


/** What the line under the sections says after a feedback (SPEC §501). */
private enum class NewsNote { UP, DOWN, LESS, FAILED }

/**
 * ERI News in «Altro» (SPEC §472, §501): the stories the server has picked and ranked (`GET /v1/news/items`), a row of sections to
 * filter by, the first story with an image as a wide card, a thumbnail on every story that has one (asynchronous, cropped down and cached, see
 * [NewsImages]), a «⋯» menu with Open / thumbs up / thumbs down / less like this (`POST /v1/news/items/{id}/feedback`) and, at the
 * bottom, the latest newsletter edition. A tap opens the article in the browser and tells the server it was read.
 * Sources, sections and the newsletter's schedule are set on the web (owner rule: settings on the web). Not linked / disabled on
 * the server = the error state with its message.
 */
@Composable
fun NewsSection(backend: SectionsBackend, profileKey: String = "") {
    val scope = rememberCoroutineScope()
    val loader = remember(backend) { Loader(scope) { backend.news() } }
    val load by loader.state.collectAsState()
    LaunchedEffect(loader) { loader.refresh() }
    var section by remember { mutableStateOf<String?>(null) }
    var note by remember { mutableStateOf<NewsNote?>(null) }
    LaunchedEffect(note) { if (note != null) { delay(2500); note = null } }
    val edition by produceState<NewsLastEdition?>(null, backend) {
        value = try { backend.newsPrefs()?.lastEdition } catch (e: CancellationException) { throw e } catch (e: Exception) { null }
    }
    val uri = LocalUriHandler.current

    fun open(s: NewsStory) {
        NewsRules.link(s)?.let { url ->
            runCatching { uri.openUri(url) }
            loader.update { NewsRules.apply(it, s.id, NewsAction.READ) }
            scope.launch { runCatching { backend.newsRead(s.id) } }
        }
    }

    fun feedback(s: NewsStory, action: NewsAction) {
        val before = (loader.state.value as? Load.Loaded)?.value ?: return
        loader.update { NewsRules.apply(it, s.id, action) }
        note = when (action) { NewsAction.UP -> NewsNote.UP; NewsAction.DOWN -> NewsNote.DOWN; else -> NewsNote.LESS }
        scope.launch {
            try { backend.newsFeedback(s.id, action.wire) } catch (e: CancellationException) { throw e } catch (e: Exception) {
                loader.update { before }
                note = NewsNote.FAILED
            }
        }
    }

    SectionFrame(stringResource(Res.string.sec_news_title)) {
        LoadBox(load, loader::refresh) { page ->
            val shown = NewsRules.stories(page, section)
            val featured = NewsRules.featured(shown)
            Column(Modifier.fillMaxSize()) {
                val names = NewsRules.sections(page)
                if (names.size > 1) {
                    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp)) {
                        TextButton({ section = null }) { Text(stringResource(Res.string.sec_news_all), color = if (section == null) BrainTheme.colors.t1 else BrainTheme.colors.t3) }
                        names.forEach { n -> TextButton({ section = n }) { Text(n, color = if (section == n) BrainTheme.colors.t1 else BrainTheme.colors.t3) } }
                    }
                }
                note?.let {
                    Text(
                        stringResource(when (it) {
                            NewsNote.UP -> Res.string.news_msg_up
                            NewsNote.DOWN -> Res.string.news_msg_down
                            NewsNote.LESS -> Res.string.news_msg_less
                            NewsNote.FAILED -> Res.string.news_feedback_failed
                        }),
                        style = BrainType.meta, color = if (it == NewsNote.FAILED) BrainTheme.colors.rose else BrainTheme.colors.t3,
                        modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp),
                    )
                }
                if (shown.isEmpty()) EmptyText(stringResource(Res.string.sec_news_empty))
                else LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = Space.xxl)) {
                    if (featured != null) item(key = "featured-${featured.id}") {
                        FeaturedStory(backend, profileKey, featured, onOpen = { open(featured) }, onFeedback = { feedback(featured, it) })
                    }
                    items(shown.filter { it !== featured }, key = { it.id }) { s ->
                        BrainListRow(
                            s.title,
                            meta = listOf(NewsRules.meta(s), s.why).filter { it.isNotBlank() }.joinToString(" · ").ifBlank { null },
                            leading = if (NewsRules.hasImage(s)) ({ NewsImage(backend, profileKey, s.id, Modifier.size(64.dp)) }) else null,
                            trailing = { StoryMenu(s, onOpen = { open(s) }, onFeedback = { feedback(s, it) }) },
                            onClick = NewsRules.link(s)?.let { { open(s) } },
                        )
                    }
                    edition?.let { ed -> item(key = "edition") { NewsletterCard(ed) } }
                }
            }
        }
    }
}

/** The top story: a 2:1 image over its section, title and one-line summary. */
@Composable
private fun FeaturedStory(backend: SectionsBackend, profileKey: String, s: NewsStory, onOpen: () -> Unit, onFeedback: (NewsAction) -> Unit) {
    val c = BrainTheme.colors
    Column(
        Modifier.fillMaxWidth().padding(horizontal = Space.margin, vertical = Space.sm).clip(RoundedCornerShape(16.dp)).background(c.s2)
            .then(if (NewsRules.link(s) != null) Modifier.clickable(onClick = onOpen) else Modifier),
    ) {
        NewsImage(backend, profileKey, s.id, Modifier.fillMaxWidth().aspectRatio(2f), wide = true, radius = 0)
        Row(Modifier.fillMaxWidth().padding(start = 14.dp, top = 10.dp, bottom = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(
                    listOf(NewsRules.meta(s), stringResource(Res.string.news_featured)).filter { it.isNotBlank() }.joinToString(" · "),
                    style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
                Text(s.title, style = BrainType.body.copy(fontWeight = FontWeight.SemiBold), color = c.t1)
                val summary = s.summary.ifBlank { s.why }
                if (summary.isNotBlank()) Text(summary, style = BrainType.bodySmall, color = c.t2, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
            StoryMenu(s, onOpen, onFeedback)
        }
    }
}

/** «⋯» with Open, thumbs up (ticked when set), thumbs down and «less like this» (what Android's long-press menu holds). */
@Composable
private fun StoryMenu(s: NewsStory, onOpen: () -> Unit, onFeedback: (NewsAction) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        IconButton({ open = true }) {
            Icon(Icons.Rounded.MoreHoriz, stringResource(Res.string.news_more_actions), tint = BrainTheme.colors.t3)
        }
        DropdownMenu(open, { open = false }) {
            if (NewsRules.link(s) != null) DropdownMenuItem({ Text(stringResource(Res.string.news_open)) }, { open = false; onOpen() })
            DropdownMenuItem(
                { Text((if (s.feedback == "up") "✓ " else "") + stringResource(Res.string.news_like)) },
                { open = false; onFeedback(NewsAction.UP) },
                leadingIcon = { Icon(Icons.Rounded.ThumbUp, null) },
            )
            DropdownMenuItem({ Text(stringResource(Res.string.news_dislike)) }, { open = false; onFeedback(NewsAction.DOWN) }, leadingIcon = { Icon(Icons.Rounded.ThumbDown, null) })
            DropdownMenuItem({ Text(stringResource(Res.string.news_less)) }, { open = false; onFeedback(NewsAction.LESS) }, leadingIcon = { Icon(Icons.Rounded.VisibilityOff, null) })
        }
    }
}

/** The latest newsletter edition («Il punto» lines); read in ERI Chat, its schedule is set on the web. */
@Composable
private fun NewsletterCard(ed: NewsLastEdition) {
    val c = BrainTheme.colors
    if (ed.title.isBlank() && ed.points.isEmpty()) return
    val kind = when (NewsRules.editionKey(ed.edition)) {
        "morning" -> stringResource(Res.string.news_edition_morning)
        "evening" -> stringResource(Res.string.news_edition_evening)
        else -> stringResource(Res.string.news_edition_last)
    }
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.margin, vertical = Space.md).clip(RoundedCornerShape(16.dp)).background(c.s2).padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(listOf(kind, ed.date).filter { it.isNotBlank() }.joinToString(" · "), style = BrainType.meta, color = c.t3)
        if (ed.title.isNotBlank()) Text(ed.title, style = BrainType.body.copy(fontWeight = FontWeight.SemiBold), color = c.t1)
        ed.points.take(5).forEach { Text("• $it", style = BrainType.bodySmall, color = c.t2) }
        Text(stringResource(Res.string.news_newsletter_hint), style = BrainType.meta, color = c.t3)
    }
}
