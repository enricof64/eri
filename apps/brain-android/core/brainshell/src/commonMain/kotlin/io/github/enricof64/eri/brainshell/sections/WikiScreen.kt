// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Article
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.automirrored.rounded.MenuBook
import androidx.compose.material.icons.automirrored.rounded.OpenInNew
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.chat.ui.PlatformBackHandler
import io.github.enricof64.eri.shared.model.WikiDoc
import io.github.enricof64.eri.shared.model.WikiDocEntry
import io.github.enricof64.eri.shared.model.WikiHit
import io.github.enricof64.eri.shared.model.WikiNotebook
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.components.MarkdownPage
import io.github.enricof64.eri.shared.text.collapseCrumbs
import io.github.enricof64.eri.shared.text.neighboursOf
import androidx.compose.runtime.remember
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

// Wiki: the SiYuan notebooks, read only (Android's screen, SPEC 602).

/** One step of the path in the wiki: where it entered and with what name. */
data class WikiCrumb(val path: String, val name: String)

data class WikiUi(
    val notebooks: Load<List<WikiNotebook>> = Load.Loading,
    val notebook: WikiNotebook? = null,
    val crumbs: List<WikiCrumb> = emptyList(),
    val docs: Load<List<WikiDocEntry>>? = null,
    val query: String = "",
    val results: Load<List<WikiHit>>? = null,
    val selectedId: String? = null,
    val selectedTitle: String = "",
    val doc: Load<WikiDoc>? = null,
    /** The pages under the open page, shown BELOW its text on the same screen (null = it has none). */
    val children: Load<List<WikiDocEntry>>? = null,
    /** Where the open page sits: notebook, ancestors, the page. A crumb with an empty path is not tappable. */
    val trail: List<WikiCrumb> = emptyList(),
    /** The pages next to the open one (for «previous / next»). */
    val siblings: List<WikiDocEntry> = emptyList(),
    /** Pages opened recently, newest first. */
    val recent: List<WikiRecent> = emptyList(),
)

data class WikiRecent(val id: String, val title: String, val entry: WikiDocEntry? = null)

/** The id inside a SiYuan path (`/20240101000000-abcdefg/20240102000000-hijklmn.sy`), null for `/` or a path without one. */
fun docIdOfPath(path: String): String? =
    path.trimEnd('/').substringAfterLast('/').removeSuffix(".sy").takeIf { Regex("""\d{14}-[0-9a-z]{7}""").matches(it) }

/** Notebooks, folders (cached: going back is instant), search and the open page. [scope] is the screen's. */
class WikiController(private val backend: KnowledgeBackend, private val scope: CoroutineScope) {
    private companion object { const val MAX_RECENT = 8 }
    private val _state = MutableStateFlow(WikiUi())
    val state: StateFlow<WikiUi> = _state.asStateFlow()
    /** The folders visited (notebook + path). */
    private val folders = HashMap<String, List<WikiDocEntry>>()
    private var listJob: Job? = null
    private var searchJob: Job? = null
    private var docJob: Job? = null
    private var childJob: Job? = null
    private var started = false

    /** The first load, once (a screen that comes back finds what it left). */
    fun start() {
        if (started) return
        started = true
        loadNotebooks()
    }

    /** Another profile: the data is another person's. */
    fun reset() {
        listJob?.cancel(); searchJob?.cancel(); docJob?.cancel(); childJob?.cancel()
        started = true
        folders.clear()
        _state.value = WikiUi()
        loadNotebooks()
    }

    fun loadNotebooks() {
        scope.launch {
            val r = loadResult { backend.wikiNotebooks() }
            _state.update { it.copy(notebooks = r) }
            val first = (r as? Load.Loaded)?.value?.firstOrNull()
            if (_state.value.notebook == null && first != null) pickNotebook(first)
        }
    }

    fun pickNotebook(nb: WikiNotebook?) {
        nb ?: return
        _state.update { it.copy(notebook = nb, crumbs = listOf(WikiCrumb("/", nb.name))) }
        loadFolder()
    }

    fun enter(d: WikiDocEntry) {
        _state.update { it.copy(crumbs = it.crumbs + WikiCrumb(d.path, d.name)) }
        loadFolder()
    }

    fun back(toIndex: Int) {
        _state.update { it.copy(crumbs = it.crumbs.take(toIndex + 1)) }
        loadFolder()
    }

    /** One level up; false when already at the root. */
    fun up(): Boolean {
        if (_state.value.crumbs.size <= 1) return false
        back(_state.value.crumbs.size - 2); return true
    }

    fun loadFolder(force: Boolean = false) {
        val nb = _state.value.notebook ?: return
        val path = _state.value.crumbs.lastOrNull()?.path ?: "/"
        val key = nb.id + path
        if (!force) folders[key]?.let { c -> _state.update { it.copy(docs = Load.Loaded(c)) }; return }
        listJob?.cancel()
        _state.update { s -> s.copy(docs = (s.docs as? Load.Loaded)?.copy(refreshing = true)?.takeIf { force } ?: Load.Loading) }
        listJob = scope.launch {
            val r = loadResult { backend.wikiDocs(nb.id, path).docs.also { folders[key] = it } }
            _state.update { it.copy(docs = r) }
        }
    }

    fun setQuery(q: String, debounceMs: Long = 0) {
        _state.update { it.copy(query = q) }
        searchJob?.cancel()
        if (q.trim().length < 2) { _state.update { it.copy(results = null) }; return }
        _state.update { it.copy(results = Load.Loading) }
        searchJob = scope.launch {
            if (debounceMs > 0) delay(debounceMs)
            val r = loadResult { backend.wikiSearch(q.trim()).results }
            _state.update { it.copy(results = r) }
        }
    }

    /** Opens a page from a search hit or a link: the path is what its text says ([WikiDoc.hpath]), not tappable. */
    fun open(id: String?, title: String = "") {
        if (id == null) { closeDoc(); return }
        showDoc(id, title, trail = listOf(WikiCrumb("", title)), entry = null, siblings = emptyList(), keepRecent = WikiRecent(id, title))
    }

    /** A tap on a page of the list: its OWN text on top and, below, the pages under it (if it has any), on one screen. */
    fun openEntry(e: WikiDocEntry) {
        val nb = _state.value.notebook?.name ?: ""
        showDoc(e.id, e.name, listOf(WikiCrumb("/", nb), WikiCrumb(e.path, e.name)), e, _state.value.let { (it.docs as? Load.Loaded)?.value }.orEmpty(), WikiRecent(e.id, e.name, e))
    }

    /** A tap on a page listed under the open one: the path grows by one. */
    fun openChild(e: WikiDocEntry) {
        val s = _state.value
        showDoc(e.id, e.name, s.trail + WikiCrumb(e.path, e.name), e, (s.children as? Load.Loaded)?.value.orEmpty(), WikiRecent(e.id, e.name, e))
    }

    /** «Previous / next» at the foot of a page: a page beside the open one (same parent, same siblings). */
    fun openSibling(e: WikiDocEntry) {
        val s = _state.value
        showDoc(e.id, e.name, s.trail.dropLast(1) + WikiCrumb(e.path, e.name), e, s.siblings, WikiRecent(e.id, e.name, e))
    }

    /** A tap on the [i]th step of the path: that ancestor (its text and its children); the notebook step closes the page. */
    fun openAncestor(i: Int) {
        val s = _state.value
        val c = s.trail.getOrNull(i) ?: return
        val id = docIdOfPath(c.path)
        if (id == null) { if (i == 0) closeDoc(); return }
        showDoc(id, c.name, s.trail.take(i + 1), WikiDocEntry(id, c.name, c.path, children = 1), emptyList(), WikiRecent(id, c.name))
    }

    /** One back = the parent: the page above the open one; from a page of the list, back to the list. */
    fun detailUp() {
        val t = _state.value.trail
        if (t.size >= 3 && docIdOfPath(t[t.size - 2].path) != null) openAncestor(t.size - 2) else closeDoc()
    }

    private fun closeDoc() {
        docJob?.cancel(); childJob?.cancel()
        _state.update { it.copy(selectedId = null, selectedTitle = "", doc = null, children = null, trail = emptyList(), siblings = emptyList()) }
    }

    private fun showDoc(id: String, title: String, trail: List<WikiCrumb>, entry: WikiDocEntry?, siblings: List<WikiDocEntry>, keepRecent: WikiRecent) {
        docJob?.cancel(); childJob?.cancel()
        val hasKids = (entry?.children ?: 0) > 0
        _state.update {
            it.copy(
                selectedId = id, selectedTitle = title, doc = Load.Loading, trail = trail, siblings = siblings,
                children = if (hasKids) Load.Loading else null,
                recent = (listOf(keepRecent) + it.recent.filter { r -> r.id != id }).take(MAX_RECENT),
            )
        }
        docJob = scope.launch {
            val r = loadResult { backend.wikiDoc(id) }
            _state.update { st ->
                if (st.selectedId != id) st else {
                    // a page reached without its ancestors (a search hit): the names of its path, from the text itself
                    val named = (r as? Load.Loaded)?.value?.hpath?.trim('/')?.split('/')?.filter { n -> n.isNotBlank() }.orEmpty()
                    val t = if (st.trail.size == 1 && st.trail[0].path.isEmpty() && named.size > 1) named.map { n -> WikiCrumb("", n) } else st.trail
                    st.copy(doc = r, trail = t)
                }
            }
        }
        val nb = _state.value.notebook
        if (hasKids && nb != null && entry != null) {
            childJob = scope.launch {
                val key = nb.id + entry.path
                val r = loadResult { folders[key] ?: backend.wikiDocs(nb.id, entry.path).docs.also { folders[key] = it } }
                _state.update { st -> if (st.selectedId == id) st.copy(children = r) else st }
            }
        }
    }

    /** Debug design gallery and the parity shots: fixed sample data, no server. [crumbs] are the names from the notebook's root down. */
    fun preview(
        notebooks: List<WikiNotebook>, notebook: WikiNotebook?, crumbs: List<String>, docs: List<WikiDocEntry>?,
        hits: List<WikiHit>? = null, openId: String? = null, openTitle: String = "", doc: WikiDoc? = null,
    ) {
        listJob?.cancel(); searchJob?.cancel(); docJob?.cancel()
        _state.value = WikiUi(
            notebooks = Load.Loaded(notebooks), notebook = notebook,
            crumbs = crumbs.mapIndexed { i, n -> WikiCrumb(if (i == 0) "/" else "/" + crumbs.drop(1).take(i).joinToString("/"), n) },
            docs = docs?.let { Load.Loaded(it) }, results = hits?.let { Load.Loaded(it) },
            selectedId = openId, selectedTitle = openTitle, doc = doc?.let { Load.Loaded(it) },
        )
    }
}

/** Wiki. [onOpenLink] = how «open in SiYuan» opens (null = the system's handler). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun WikiScreen(controller: WikiController, onOpenLink: ((String) -> Unit)? = null) {
    val ui by controller.state.collectAsStateWithLifecycle()
    val open = rememberLinkOpener(onOpenLink)
    androidx.compose.runtime.LaunchedEffect(controller) { controller.start() }
    ListDetail(
        hasSelection = ui.selectedId != null,
        onCloseDetail = { controller.detailUp() },
        list = { _ ->
            // back up the hierarchy before leaving the section
            if (ui.selectedId == null && ui.crumbs.size > 1 && ui.results == null) PlatformBackHandler { controller.up() }
            Column(Modifier.fillMaxSize()) {
                SectionHeader(stringResource(Res.string.sec_wiki_title), stringResource(Res.string.kn_wiki_sub))
                var text by rememberSaveable { mutableStateOf(ui.query) }
                SearchField(text, { text = it; controller.setQuery(it, 400) }, stringResource(Res.string.sec_wiki_search), onSearch = { controller.setQuery(text) })
                val results = ui.results
                if (results != null) {
                    KnowledgeBox(results, onRetry = { controller.setQuery(ui.query) }) { hits, _ ->
                        if (hits.isEmpty()) EmptyHint(Icons.AutoMirrored.Rounded.MenuBook, stringResource(Res.string.kn_wiki_hits_none))
                        else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                            items(hits, key = { it.id }) { h -> HitRow(h, h.id == ui.selectedId) { controller.open(h.id, h.title) } }
                        }
                    }
                } else {
                    KnowledgeBox(ui.notebooks, onRetry = controller::loadNotebooks) { nbs, _ ->
                        Column(Modifier.fillMaxSize()) {
                            if (nbs.isEmpty()) { EmptyHint(Icons.AutoMirrored.Rounded.MenuBook, stringResource(Res.string.kn_wiki_no_books)); return@Column }
                            ChipRow(nbs, ui.notebook, { it.name }, { controller.pickNotebook(it) }, allLabel = null)
                            RecentRow(ui.recent) { r -> r.entry?.let(controller::openEntry) ?: controller.open(r.id, r.title) }
                            Crumbs(ui.crumbs, controller::back)
                            ui.docs?.let { d ->
                                KnowledgeBox(d, onRetry = { controller.loadFolder(true) }) { docs, refreshing ->
                                    PullToRefreshBox(isRefreshing = refreshing, onRefresh = { controller.loadFolder(true) }, modifier = Modifier.fillMaxSize()) {
                                        if (docs.isEmpty()) EmptyHint(Icons.Rounded.FolderOpen, stringResource(Res.string.kn_wiki_empty_folder))
                                        else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                                            items(docs, key = { it.id }) { e ->
                                                DocRow(e, e.id == ui.selectedId, onOpen = { controller.openEntry(e) })
                                                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant, modifier = Modifier.padding(horizontal = Space.gutter))
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        },
        detail = { wide -> ui.selectedId?.let { WikiDocPane(ui, wide, controller, open) } },
        emptyDetail = { EmptyHint(Icons.AutoMirrored.Rounded.Article, stringResource(Res.string.kn_wiki_pick)) },
    )
}

@Composable
private fun Crumbs(crumbs: List<WikiCrumb>, onPick: (Int) -> Unit, tappableLast: Boolean = false) {
    if (crumbs.size <= 1) return
    val shown = remember(crumbs) { collapseCrumbs(crumbs.map { it.name }, 4) }
    val scroll = rememberScrollState()
    androidx.compose.runtime.LaunchedEffect(crumbs) { scroll.scrollTo(scroll.maxValue) }
    Row(Modifier.fillMaxWidth().horizontalScroll(scroll).padding(horizontal = Space.md), verticalAlignment = Alignment.CenterVertically) {
        shown.forEachIndexed { n, c ->
            if (n > 0) Icon(Icons.AutoMirrored.Rounded.KeyboardArrowRight, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
            val i = c.index
            TextButton(onClick = { if (i != null) onPick(i) }, enabled = i != null && (tappableLast || i < crumbs.size - 1)) {
                Text(c.label, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 180.dp))
            }
        }
    }
    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
}

@Composable
private fun DocRow(e: WikiDocEntry, selected: Boolean, onOpen: () -> Unit) {
    // A tap opens the page's own text AND the pages under it, on one screen: the count and the chevron only hint that there is more.
    DirectoryRow(
        e.name.ifBlank { stringResource(Res.string.kn_untitled) }, selected, onOpen, titleLines = 2,
        leading = { LeadingTile(if (e.children > 0) Icons.Rounded.FolderOpen else Icons.AutoMirrored.Rounded.Article) },
        trailing = if (e.children > 0) ({
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("${e.children}", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Icon(Icons.AutoMirrored.Rounded.KeyboardArrowRight, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }) else null,
    )
}

@Composable
private fun RecentRow(recent: List<WikiRecent>, onPick: (WikiRecent) -> Unit) {
    if (recent.isEmpty()) return
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = Space.md), verticalAlignment = Alignment.CenterVertically) {
        Text(stringResource(Res.string.kn_wiki_recent), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(end = Space.sm))
        recent.forEach { r ->
            TextButton(onClick = { onPick(r) }) { Text(r.title.ifBlank { stringResource(Res.string.kn_untitled) }, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 160.dp)) }
        }
    }
}

@Composable
private fun HitRow(h: WikiHit, selected: Boolean, onClick: () -> Unit) {
    DirectoryRow(
        h.title.ifBlank { stringResource(Res.string.kn_untitled) }, selected, onClick, titleLines = 2,
        leading = { LeadingTile(Icons.AutoMirrored.Rounded.Article) },
        meta = h.hpath.asBreadcrumb(),
        body = h.snippet.takeIf { it.isNotBlank() && it != h.title },
        trailing = h.notebookName?.let { nb -> { Tag(nb, BrainTheme.colors.lilac) } },
    )
}

@Composable
private fun WikiDocPane(ui: WikiUi, wide: Boolean, controller: WikiController, openLink: (String) -> Unit) {
    val d = (ui.doc as? Load.Loaded)?.value
    val labels = ChatMarkdownLabels(
        copyCode = stringResource(Res.string.work_md_copy_code), copied = stringResource(Res.string.work_md_copied), code = stringResource(Res.string.work_md_code),
    )
    Column(Modifier.fillMaxSize()) {
        DetailTopBar(d?.title?.ifBlank { null } ?: ui.selectedTitle, wide, onBack = { controller.detailUp() }) {
            d?.link?.let { l -> IconButton(onClick = { openLink(l) }) { Icon(Icons.AutoMirrored.Rounded.OpenInNew, stringResource(Res.string.kn_open_siyuan)) } }
        }
        // the page's tree path stays under the title bar (sticky), tappable up to the parent
        Crumbs(ui.trail, controller::openAncestor)
        KnowledgeBox(ui.doc ?: Load.Loading, onRetry = { controller.open(ui.selectedId, ui.selectedTitle) }) { doc, _ ->
            val kids = (ui.children as? Load.Loaded)?.value.orEmpty()
            val near = neighboursOf(ui.siblings) { it.id == ui.selectedId }
            MarkdownPage(
                md = doc.body.ifBlank { stringResource(Res.string.kn_wiki_blank) }, labels = labels,
                outlineLabel = stringResource(Res.string.kn_wiki_outline), modifier = Modifier.fillMaxSize().widthIn(max = 760.dp),
                header = { Text(doc.title.ifBlank { ui.selectedTitle }, style = MaterialTheme.typography.headlineSmall) },
                footer = {
                    if (doc.truncated) Text(stringResource(Res.string.kn_wiki_cut), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary, modifier = Modifier.padding(top = Space.md))
                    if (ui.children != null) {
                        Text(stringResource(Res.string.kn_wiki_children), style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.md))
                        kids.forEach { e ->
                            DocRow(e, false, onOpen = { controller.openChild(e) })
                        }
                    }
                    if (near.previous != null || near.next != null) {
                        Row(Modifier.fillMaxWidth().padding(top = Space.md), horizontalArrangement = androidx.compose.foundation.layout.Arrangement.SpaceBetween) {
                            near.previous?.let { p -> TextButton(onClick = { controller.openSibling(p) }) { Text("‹ " + stringResource(Res.string.kn_wiki_prev) + ": " + p.name, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 150.dp)) } }
                            Spacer(Modifier.weight(1f))
                            near.next?.let { n -> TextButton(onClick = { controller.openSibling(n) }) { Text(stringResource(Res.string.kn_wiki_next) + ": " + n.name + " ›", maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 150.dp)) } }
                        }
                    }
                    Spacer(Modifier.height(Space.xxl))
                },
            )
        }
    }
}
