package io.github.enricof64.eri.ui.sections

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.automirrored.rounded.OpenInNew
import androidx.compose.material.icons.automirrored.rounded.Article
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.automirrored.rounded.MenuBook
import androidx.compose.material3.AssistChip
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.WikiDoc
import io.github.enricof64.eri.shared.model.WikiDocEntry
import io.github.enricof64.eri.shared.model.WikiHit
import io.github.enricof64.eri.shared.model.WikiNotebook
import io.github.enricof64.eri.ui.components.MarkdownText
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import io.github.enricof64.eri.brainshell.sections.LeadingTile
import io.github.enricof64.eri.brainshell.sections.DirectoryRow
import io.github.enricof64.eri.brainshell.sections.SectionHeader

/** Un passo del percorso nella wiki: dove si è entrati e con che nome. */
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

class WikiViewModel(app: AppContainer) : SectionViewModel(app) {
    private val _state = MutableStateFlow(WikiUi())
    val state: StateFlow<WikiUi> = _state.asStateFlow()
    /** Cache delle cartelle visitate (taccuino + percorso): tornare indietro è istantaneo. */
    private val folders = HashMap<String, List<WikiDocEntry>>()
    private var listJob: Job? = null
    private var searchJob: Job? = null
    private var docJob: Job? = null

    init { loadNotebooks() }
    override fun onProfileChanged() { folders.clear(); _state.value = WikiUi(); loadNotebooks() }

    fun loadNotebooks() {
        viewModelScope.launch {
            val r = try {
                Load.Ok(repo.api().wikiNotebooks())
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Wiki non disponibile")
            }
            _state.update { it.copy(notebooks = r) }
            val first = (r as? Load.Ok)?.data?.firstOrNull()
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

    /** Indietro di un livello; false se si è già alla radice. */
    fun up(): Boolean {
        if (_state.value.crumbs.size <= 1) return false
        back(_state.value.crumbs.size - 2); return true
    }

    fun loadFolder(force: Boolean = false) {
        val nb = _state.value.notebook ?: return
        val path = _state.value.crumbs.lastOrNull()?.path ?: "/"
        val key = nb.id + path
        if (!force) folders[key]?.let { c -> _state.update { it.copy(docs = Load.Ok(c)) }; return }
        listJob?.cancel()
        _state.update { s -> s.copy(docs = (s.docs as? Load.Ok)?.copy(refreshing = true)?.takeIf { force } ?: Load.Loading) }
        listJob = viewModelScope.launch {
            val r = try {
                Load.Ok(repo.api().wikiDocs(nb.id, path).docs.also { folders[key] = it })
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Pagine non disponibili")
            }
            _state.update { it.copy(docs = r) }
        }
    }

    fun setQuery(q: String, debounceMs: Long = 0) {
        _state.update { it.copy(query = q) }
        searchJob?.cancel()
        if (q.trim().length < 2) { _state.update { it.copy(results = null) }; return }
        _state.update { it.copy(results = Load.Loading) }
        searchJob = viewModelScope.launch {
            if (debounceMs > 0) delay(debounceMs)
            val r = try {
                Load.Ok(repo.api().wikiSearch(q.trim()).results)
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Ricerca non riuscita")
            }
            _state.update { it.copy(results = r) }
        }
    }

    fun open(id: String?, title: String = "") {
        docJob?.cancel()
        _state.update { it.copy(selectedId = id, selectedTitle = title, doc = if (id == null) null else Load.Loading) }
        if (id == null) return
        docJob = viewModelScope.launch {
            val r = try {
                Load.Ok(repo.api().wikiDoc(id))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Pagina non disponibile")
            }
            _state.update { it.copy(doc = r) }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun WikiScreen() {
    val app = LocalContext.current.container
    val vm = viewModel { WikiViewModel(app) }
    val ui by vm.state.collectAsStateWithLifecycle()
    ListDetail(
        hasSelection = ui.selectedId != null,
        onCloseDetail = { vm.open(null) },
        list = { _ ->
            // Indietro nella gerarchia prima di uscire dalla sezione
            androidx.activity.compose.BackHandler(enabled = ui.selectedId == null && ui.crumbs.size > 1 && ui.results == null) { vm.up() }
            Column(Modifier.fillMaxSize()) {
                SectionHeader("Wiki", "SiYuan · sola lettura")
                var text by rememberSaveable { mutableStateOf(ui.query) }
                SearchField(text, { text = it; vm.setQuery(it, 400) }, "Cerca nella wiki…", onSearch = { vm.setQuery(text) })
                val results = ui.results
                if (results != null) {
                    LoadBox(results, onRetry = { vm.setQuery(ui.query) }) { hits, _ ->
                        if (hits.isEmpty()) EmptyHint(Icons.AutoMirrored.Rounded.MenuBook, "Nessuna pagina trovata")
                        else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                            items(hits, key = { it.id }) { h -> HitRow(h, h.id == ui.selectedId) { vm.open(h.id, h.title) } }
                        }
                    }
                } else {
                    LoadBox(ui.notebooks, onRetry = vm::loadNotebooks) { nbs, _ ->
                        Column(Modifier.fillMaxSize()) {
                            if (nbs.isEmpty()) { EmptyHint(Icons.AutoMirrored.Rounded.MenuBook, "Nessun taccuino visibile da questo profilo"); return@Column }
                            ChipRow(nbs, ui.notebook, { it.name }, { vm.pickNotebook(it) }, allLabel = null)
                            Crumbs(ui.crumbs, vm::back)
                            ui.docs?.let { d ->
                                LoadBox(d, onRetry = { vm.loadFolder(true) }) { docs, refreshing ->
                                    PullToRefreshBox(isRefreshing = refreshing, onRefresh = { vm.loadFolder(true) }, modifier = Modifier.fillMaxSize()) {
                                        if (docs.isEmpty()) EmptyHint(Icons.Rounded.FolderOpen, "Cartella vuota")
                                        else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                                            items(docs, key = { it.id }) { e ->
                                                DocRow(e, e.id == ui.selectedId, onOpen = { vm.open(e.id, e.name) }, onEnter = { vm.enter(e) })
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
        detail = { wide -> ui.selectedId?.let { WikiDocPane(ui, wide, vm) } },
        emptyDetail = { EmptyHint(Icons.AutoMirrored.Rounded.Article, "Apri una pagina per leggerla") },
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
        e.name.ifBlank { "(senza titolo)" }, selected, onOpen, titleLines = 2,
        leading = { LeadingTile(if (e.children > 0) Icons.Rounded.FolderOpen else Icons.AutoMirrored.Rounded.Article) },
        trailing = if (e.children > 0) ({
            io.github.enricof64.eri.ui.components.BrainButton("${e.children}", onEnter, filled = false, height = 32.dp, icon = Icons.AutoMirrored.Rounded.KeyboardArrowRight)
        }) else null,
    )
}

@Composable
private fun HitRow(h: WikiHit, selected: Boolean, onClick: () -> Unit) {
    DirectoryRow(
        h.title.ifBlank { "(senza titolo)" }, selected, onClick, titleLines = 2,
        leading = { LeadingTile(Icons.AutoMirrored.Rounded.Article) },
        meta = h.hpath.trimStart('/').replace("/", " › "),
        body = h.snippet.takeIf { it.isNotBlank() && it != h.title },
        trailing = h.notebookName?.let { nb -> { Tag(nb, BrainTheme.colors.lilac) } },
    )
}

@Composable
private fun WikiDocPane(ui: WikiUi, wide: Boolean, vm: WikiViewModel) {
    val ctx = LocalContext.current
    val d = (ui.doc as? Load.Ok)?.data
    Column(Modifier.fillMaxSize()) {
        DetailTopBar(d?.title?.ifBlank { null } ?: ui.selectedTitle, wide, onBack = { vm.open(null) }) {
            d?.link?.let { l -> IconButton(onClick = { openLink(ctx, l) }) { Icon(Icons.AutoMirrored.Rounded.OpenInNew, "Apri in SiYuan") } }
        }
        LoadBox(ui.doc ?: Load.Loading, onRetry = { vm.open(ui.selectedId, ui.selectedTitle) }) { doc, _ ->
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Space.gutter, vertical = Space.sm)) {
                if (doc.hpath.isNotBlank() && doc.hpath.trim('/') != doc.title) Text(doc.hpath.trimStart('/').replace("/", " › "), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.height(Space.sm))
                SelectionContainer { MarkdownText(doc.body.ifBlank { "_(pagina vuota)_" }, Modifier.widthIn(max = 760.dp)) }
                if (doc.truncated) Text("… pagina troncata: aprila in SiYuan per il resto", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary, modifier = Modifier.padding(top = Space.md))
                Spacer(Modifier.height(Space.xxl))
            }
        }
    }
}
