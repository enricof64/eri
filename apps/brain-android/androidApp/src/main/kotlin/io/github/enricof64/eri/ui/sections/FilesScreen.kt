package io.github.enricof64.eri.ui.sections

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.OpenInNew
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.FindInPage
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.FileDoc
import io.github.enricof64.eri.shared.model.FileHit
import io.github.enricof64.eri.shared.model.FileSource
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

data class FilesUi(
    val query: String = "",
    val source: FileSource = FileSource.ALL,
    /** null = nessuna ricerca ancora: si mostra l'invito a cercare. */
    val results: Load<List<FileHit>>? = null,
    val selected: FileHit? = null,
    val doc: Load<FileDoc>? = null,
)

class FilesViewModel(app: AppContainer) : SectionViewModel(app) {
    private val _state = MutableStateFlow(FilesUi())
    val state: StateFlow<FilesUi> = _state.asStateFlow()
    private var job: Job? = null
    private var docJob: Job? = null

    // A search still running for the previous profile must not land in the new one's list.
    override fun onProfileChanged() { job?.cancel(); docJob?.cancel(); _state.value = FilesUi() }

    fun setQuery(q: String, debounceMs: Long = 0) { _state.update { it.copy(query = q) }; search(debounceMs) }
    fun setSource(s: FileSource?) { _state.update { it.copy(source = s ?: FileSource.ALL) }; search() }

    fun search(debounceMs: Long = 0) {
        job?.cancel()
        val q = _state.value.query.trim()
        if (q.length < 2) { _state.update { it.copy(results = null) }; return }
        _state.update { it.copy(results = Load.Loading) }
        job = viewModelScope.launch {
            if (debounceMs > 0) delay(debounceMs)
            val r = try {
                Load.Ok(repo.api().searchFiles(q, _state.value.source.key, limit = 25).results)
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Ricerca non riuscita")
            }
            _state.update { it.copy(results = r) }
        }
    }

    fun open(hit: FileHit?) {
        docJob?.cancel()
        _state.update { it.copy(selected = hit, doc = if (hit == null) null else Load.Loading) }
        if (hit == null) return
        docJob = viewModelScope.launch {
            val r = try {
                Load.Ok(repo.api().file(hit.docId, hit.userId, hit.source))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Documento non disponibile")
            }
            _state.update { it.copy(doc = r) }
        }
    }
}

@androidx.compose.runtime.Composable @androidx.compose.runtime.ReadOnlyComposable
fun sourceColor(source: String?): Color = when (source) {
    "paperless" -> BrainTheme.colors.amber
    "nextcloud" -> BrainTheme.colors.aqua
    "siyuan", "affine" -> BrainTheme.colors.lilac
    "monica", "calendar" -> BrainTheme.colors.rose
    else -> BrainTheme.colors.t2
}

@Composable
fun FilesScreen() {
    val app = LocalContext.current.container
    val vm = viewModel { FilesViewModel(app) }
    val ui by vm.state.collectAsStateWithLifecycle()
    // Whose documents are "mine": the active profile's user (no hard-coded name).
    val me = app.profiles.state.collectAsStateWithLifecycle().value.active?.userId
    ListDetail(
        hasSelection = ui.selected != null,
        onCloseDetail = { vm.open(null) },
        list = { _ ->
            Column(Modifier.fillMaxSize()) {
                SectionHeader("Documenti", "Paperless, Nextcloud, wiki e note — tutto in una ricerca")
                var text by rememberSaveable { mutableStateOf(ui.query) }
                SearchField(text, { text = it; vm.setQuery(it, 450) }, "Cerca nei documenti…", onSearch = { vm.setQuery(text) })
                ChipRow(FileSource.entries.drop(1), ui.source.takeIf { it != FileSource.ALL }, { it.label }, vm::setSource)
                when (val r = ui.results) {
                    null -> EmptyHint(Icons.Rounded.FindInPage, "Cerca per contenuto: «rata del mutuo», «contratto internet», «codice wifi»…")
                    else -> LoadBox(r, onRetry = { vm.search() }, refreshable = true) { hits, _ ->
                        if (hits.isEmpty()) EmptyHint(Icons.Rounded.Description, "Nessun documento trovato")
                        else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                            items(hits, key = { (it.userId ?: "") + it.docId }) { h ->
                                FileRow(h, h.docId == ui.selected?.docId, me) { vm.open(h) }
                                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant, modifier = Modifier.padding(horizontal = Space.gutter))
                            }
                        }
                    }
                }
            }
        },
        detail = { wide -> ui.selected?.let { FileDetail(it, ui.doc, wide, vm) } },
        emptyDetail = { EmptyHint(Icons.Rounded.Description, "Apri un risultato per leggerne il testo") },
    )
}

@Composable
private fun FileRow(h: FileHit, selected: Boolean, me: String?, onClick: () -> Unit) {
    val owner = h.userId?.takeIf { !it.equals(me, ignoreCase = true) }
    DirectoryRow(
        h.displayTitle, selected, onClick, titleLines = 2,
        leading = { LeadingTile(Icons.Rounded.Description) },
        meta = listOfNotNull(h.source, owner).joinToString(" · "),
        body = h.snippet.replace('\n', ' '),
        trailing = { Tag(h.source ?: "?", sourceColor(h.source)) },
    )
}

@Composable
private fun FileDetail(hit: FileHit, doc: Load<FileDoc>?, wide: Boolean, vm: FilesViewModel) {
    val ctx = LocalContext.current
    val link = (doc as? Load.Ok)?.data?.link ?: hit.link
    Column(Modifier.fillMaxSize()) {
        DetailTopBar(hit.displayTitle, wide, onBack = { vm.open(null) }) {
            if (link != null) IconButton(onClick = { openLink(ctx, link) }) { Icon(Icons.AutoMirrored.Rounded.OpenInNew, "Apri alla fonte") }
        }
        LoadBox(doc ?: Load.Loading, onRetry = { vm.open(hit) }) { d, _ ->
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Space.gutter, vertical = Space.sm)) {
                Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    Tag(d.source ?: "?", sourceColor(d.source))
                    Tag("${d.chunks} parti", MaterialTheme.colorScheme.onSurfaceVariant)
                    if (link == null) Tag("link alla fonte non disponibile", MaterialTheme.colorScheme.onSurfaceVariant)
                }
                Spacer(Modifier.height(Space.md))
                Text(d.title.ifBlank { hit.displayTitle }, style = MaterialTheme.typography.titleLarge)
                Spacer(Modifier.height(Space.md))
                SelectionContainer {
                    Text(d.text.ifBlank { "(documento senza testo)" }, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.widthIn(max = 760.dp))
                }
                if (d.truncated) Text("… testo troncato: apri la fonte per il resto", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary, modifier = Modifier.padding(top = Space.md))
                Spacer(Modifier.height(Space.xxl))
            }
        }
    }
}
