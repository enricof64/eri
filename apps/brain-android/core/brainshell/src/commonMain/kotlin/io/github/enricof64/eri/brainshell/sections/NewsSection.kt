package io.github.enricof64.eri.brainshell.sections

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
}

/**
 * ERI News in «Altro» (SPEC §472): the stories the server has picked and ranked (`GET /v1/news/items`), a row of sections to filter by,
 * a tap opens the article in the browser and tells the server it was read (`feedback read`). Read only: sources, sections and the
 * newsletter are set on the web (owner rule: settings on the web). Not linked / disabled on the server = the error state with its message.
 */
@Composable
fun NewsSection(backend: SectionsBackend) {
    val scope = rememberCoroutineScope()
    val loader = remember(backend) { Loader(scope) { backend.news() } }
    val load by loader.state.collectAsState()
    LaunchedEffect(loader) { loader.refresh() }
    var section by remember { mutableStateOf<String?>(null) }
    val uri = LocalUriHandler.current
    SectionFrame(stringResource(Res.string.sec_news_title)) {
        LoadBox(load, loader::refresh) { page ->
            val shown = NewsRules.stories(page, section)
            Column(Modifier.fillMaxSize()) {
                val names = NewsRules.sections(page)
                if (names.size > 1) {
                    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp)) {
                        TextButton({ section = null }) { Text(stringResource(Res.string.sec_news_all), color = if (section == null) BrainTheme.colors.t1 else BrainTheme.colors.t3) }
                        names.forEach { n -> TextButton({ section = n }) { Text(n, color = if (section == n) BrainTheme.colors.t1 else BrainTheme.colors.t3) } }
                    }
                }
                if (shown.isEmpty()) EmptyText(stringResource(Res.string.sec_news_empty))
                else LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = Space.xxl)) {
                    items(shown, key = { it.id }) { s ->
                        BrainListRow(
                            s.title,
                            meta = listOf(NewsRules.meta(s), s.why).filter { it.isNotBlank() }.joinToString(" · ").ifBlank { null },
                            onClick = NewsRules.link(s)?.let { url ->
                                {
                                    runCatching { uri.openUri(url) }
                                    scope.launch { runCatching { backend.newsRead(s.id) } }
                                }
                            },
                        )
                    }
                }
            }
        }
    }
}
