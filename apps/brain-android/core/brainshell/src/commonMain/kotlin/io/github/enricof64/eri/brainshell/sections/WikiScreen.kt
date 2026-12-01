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
import io.github.enricof64.eri.ui.components.MarkdownText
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
)

/** Notebooks, folders (cached: going back is instant), search and the open page. [scope] is the screen's. */
class WikiController(private val backend: KnowledgeBackend, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(WikiUi())
    val state: StateFlow<WikiUi> = _state.asStateFlow()
    /** The folders visited (notebook + path). */
    private val folders = HashMap<String, List<WikiDocEntry>>()
    private var listJob: Job? = null
    private var searchJob: Job? = null
    private var docJob: Job? = null
    private var started = false

    /** The first load, once (a screen that comes back finds what it left). */
    fun start() {
        if (started) return
        started = true
        loadNotebooks()
    }

    /** Another profile: the data is another person's. */
    fun reset() {
        listJob?.cancel(); searchJob?.cancel(); docJob?.cancel()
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

    fun open(id: String?, title: String = "") {
        docJob?.cancel()
        _state.update { it.copy(selectedId = id, selectedTitle = title, doc = if (id == null) null else Load.Loading) }
        if (id == null) return
        docJob = scope.launch {
            val r = loadResult { backend.wikiDoc(id) }
            _state.update { it.copy(doc = r) }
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
        onCloseDetail = { controller.open(null) },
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
                            Crumbs(ui.crumbs, controller::back)
                            ui.docs?.let { d ->
                                KnowledgeBox(d, onRetry = { controller.loadFolder(true) }) { docs, refreshing ->
                                    PullToRefreshBox(isRefreshing = refreshing, onRefresh = { controller.loadFolder(true) }, modifier = Modifier.fillMaxSize()) {
                                        if (docs.isEmpty()) EmptyHint(Icons.Rounded.FolderOpen, stringResource(Res.string.kn_wiki_empty_folder))
                                        else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                                            items(docs, key = { it.id }) { e ->
                                                DocRow(e, e.id == ui.selectedId, onOpen = { controller.open(e.id, e.name) }, onEnter = { controller.enter(e) })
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
private fun Crumbs(crumbs: List<WikiCrumb>, onPick: (Int) -> Unit) {
    if (crumbs.size <= 1) return
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = Space.md),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        crumbs.forEachIndexed { i, c ->
            if (i > 0) Icon(Icons.AutoMirrored.Rounded.KeyboardArrowRight, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
            TextButton(onClick = { onPick(i) }, enabled = i < crumbs.size - 1) {
                Text(c.name, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 180.dp))
            }
        }
    }
}

@Composable
private fun DocRow(e: WikiDocEntry, selected: Boolean, onOpen: () -> Unit, onEnter: () -> Unit) {
    DirectoryRow(
        e.name.ifBlank { stringResource(Res.string.kn_untitled) }, selected, onOpen, titleLines = 2,
        leading = { LeadingTile(if (e.children > 0) Icons.Rounded.FolderOpen else Icons.AutoMirrored.Rounded.Article) },
        trailing = if (e.children > 0) ({
            BrainButton("${e.children}", onEnter, filled = false, height = 32.dp, icon = Icons.AutoMirrored.Rounded.KeyboardArrowRight)
        }) else null,
    )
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
    Column(Modifier.fillMaxSize()) {
        DetailTopBar(d?.title?.ifBlank { null } ?: ui.selectedTitle, wide, onBack = { controller.open(null) }) {
            d?.link?.let { l -> IconButton(onClick = { openLink(l) }) { Icon(Icons.AutoMirrored.Rounded.OpenInNew, stringResource(Res.string.kn_open_siyuan)) } }
        }
        KnowledgeBox(ui.doc ?: Load.Loading, onRetry = { controller.open(ui.selectedId, ui.selectedTitle) }) { doc, _ ->
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Space.gutter, vertical = Space.sm)) {
                if (doc.hpath.isNotBlank() && doc.hpath.trim('/') != doc.title) Text(doc.hpath.asBreadcrumb(), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.height(Space.sm))
                SelectionContainer { MarkdownText(doc.body.ifBlank { stringResource(Res.string.kn_wiki_blank) }, Modifier.widthIn(max = 760.dp)) }
                if (doc.truncated) Text(stringResource(Res.string.kn_wiki_cut), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary, modifier = Modifier.padding(top = Space.md))
                Spacer(Modifier.height(Space.xxl))
            }
        }
    }
}
