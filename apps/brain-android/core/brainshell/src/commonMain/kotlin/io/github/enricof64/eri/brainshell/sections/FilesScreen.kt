// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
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
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.FileDoc
import io.github.enricof64.eri.shared.model.FileHit
import io.github.enricof64.eri.shared.model.FileSource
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
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

// Documenti: one search across Paperless, Nextcloud, the wiki and the notes (Android's screen, SPEC 602).

data class FilesUi(
    val query: String = "",
    val source: FileSource = FileSource.ALL,
    /** null = no search yet: the screen invites to search. */
    val results: Load<List<FileHit>>? = null,
    val selected: FileHit? = null,
    val doc: Load<FileDoc>? = null,
)

/** The search (debounced, by source) and the open document of Documenti. [scope] is the screen's (a view model's, the shell's). */
class FilesController(private val backend: KnowledgeBackend, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(FilesUi())
    val state: StateFlow<FilesUi> = _state.asStateFlow()
    private var job: Job? = null
    private var docJob: Job? = null

    /** Another profile: a search still running for the previous one must not land in the new one's list. */
    fun reset() { job?.cancel(); docJob?.cancel(); _state.value = FilesUi() }

    fun setQuery(q: String, debounceMs: Long = 0) { _state.update { it.copy(query = q) }; search(debounceMs) }
    fun setSource(s: FileSource?) { _state.update { it.copy(source = s ?: FileSource.ALL) }; search() }

    fun search(debounceMs: Long = 0) {
        job?.cancel()
        val q = _state.value.query.trim()
        if (q.length < 2) { _state.update { it.copy(results = null) }; return }
        _state.update { it.copy(results = Load.Loading) }
        job = scope.launch {
            if (debounceMs > 0) delay(debounceMs)
            val r = loadResult { backend.searchFiles(q, _state.value.source.key, limit = 25).results }
            _state.update { it.copy(results = r) }
        }
    }

    fun open(hit: FileHit?) {
        docJob?.cancel()
        _state.update { it.copy(selected = hit, doc = if (hit == null) null else Load.Loading) }
        if (hit == null) return
        docJob = scope.launch {
            val r = loadResult { backend.file(hit.docId, hit.userId, hit.source) }
            _state.update { it.copy(doc = r) }
        }
    }

    /** Debug design gallery and the parity shots: fixed sample data, no server. */
    fun preview(source: FileSource, hits: List<FileHit>?, selected: FileHit?, doc: FileDoc?) {
        job?.cancel(); docJob?.cancel()
        _state.value = FilesUi(source = source, results = hits?.let { Load.Loaded(it) }, selected = selected, doc = doc?.let { Load.Loaded(it) })
    }
}

@Composable
internal fun sourceColor(source: String?): Color = when (source) {
    "paperless" -> BrainTheme.colors.amber
    "nextcloud" -> BrainTheme.colors.aqua
    "siyuan", "affine" -> BrainTheme.colors.lilac
    "monica", "calendar" -> BrainTheme.colors.rose
    else -> BrainTheme.colors.t2
}

private fun sourceLabel(s: FileSource): StringResource = when (s) {
    FileSource.ALL -> Res.string.chip_all
    FileSource.PAPERLESS -> Res.string.kn_src_paperless
    FileSource.NEXTCLOUD -> Res.string.kn_src_nextcloud
    FileSource.SIYUAN -> Res.string.kn_src_siyuan
    FileSource.AFFINE -> Res.string.kn_src_affine
    FileSource.HINOTES -> Res.string.kn_src_hinotes
    FileSource.CALENDAR -> Res.string.kn_src_calendar
    FileSource.MONICA -> Res.string.kn_src_monica
}

/** Opens a link; the default is the system's handler (Android passes its own, with the «no app» toast). */
@Composable
internal fun rememberLinkOpener(slot: ((String) -> Unit)?): (String) -> Unit {
    val uri = LocalUriHandler.current
    return slot ?: { url -> try { uri.openUri(url) } catch (_: Exception) { } }
}

/**
 * Documenti. [me] = the active profile's user: the documents of another person of the household name their owner.
 * [onOpenLink] = how a link opens (null = the system's handler). [extra] = a row under the header (the «To tidy» panel of the filing assistant).
 */
@Composable
fun FilesScreen(controller: FilesController, me: String? = null, onOpenLink: ((String) -> Unit)? = null, extra: (@Composable () -> Unit)? = null) {
    val ui by controller.state.collectAsStateWithLifecycle()
    val open = rememberLinkOpener(onOpenLink)
    ListDetail(
        hasSelection = ui.selected != null,
        onCloseDetail = { controller.open(null) },
        list = { _ ->
            Column(Modifier.fillMaxSize()) {
                SectionHeader(stringResource(Res.string.sec_files_title), stringResource(Res.string.kn_files_sub))
                extra?.invoke()
                var text by rememberSaveable { mutableStateOf(ui.query) }
                SearchField(text, { text = it; controller.setQuery(it, 450) }, stringResource(Res.string.sec_files_search), onSearch = { controller.setQuery(text) })
                val labels = FileSource.entries.drop(1).associateWith { stringResource(sourceLabel(it)) }
                ChipRow(FileSource.entries.drop(1), ui.source.takeIf { it != FileSource.ALL }, { labels.getValue(it) }, controller::setSource)
                when (val r = ui.results) {
                    null -> EmptyHint(Icons.Rounded.FindInPage, stringResource(Res.string.kn_files_hint))
                    else -> KnowledgeBox(r, onRetry = { controller.search() }, refreshable = true) { hits, _ ->
                        if (hits.isEmpty()) EmptyHint(Icons.Rounded.Description, stringResource(Res.string.kn_files_none))
                        else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                            items(hits, key = { (it.userId ?: "") + it.docId }) { h ->
                                FileRow(h, h.docId == ui.selected?.docId, me) { controller.open(h) }
                                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant, modifier = Modifier.padding(horizontal = Space.gutter))
                            }
                        }
                    }
                }
            }
        },
        detail = { wide -> ui.selected?.let { FileDetail(it, ui.doc, wide, controller, open) } },
        emptyDetail = { EmptyHint(Icons.Rounded.Description, stringResource(Res.string.kn_files_pick)) },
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
private fun FileDetail(hit: FileHit, doc: Load<FileDoc>?, wide: Boolean, controller: FilesController, openLink: (String) -> Unit) {
    val link = (doc as? Load.Loaded)?.value?.link ?: hit.link
    Column(Modifier.fillMaxSize()) {
        DetailTopBar(hit.displayTitle, wide, onBack = { controller.open(null) }) {
            if (link != null) IconButton(onClick = { openLink(link) }) { Icon(Icons.AutoMirrored.Rounded.OpenInNew, stringResource(Res.string.kn_open_source)) }
        }
        KnowledgeBox(doc ?: Load.Loading, onRetry = { controller.open(hit) }) { d, _ ->
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Space.gutter, vertical = Space.sm)) {
                Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    Tag(d.source ?: "?", sourceColor(d.source))
                    Tag(stringResource(Res.string.kn_parts, d.chunks), MaterialTheme.colorScheme.onSurfaceVariant)
                    if (link == null) Tag(stringResource(Res.string.kn_no_link), MaterialTheme.colorScheme.onSurfaceVariant)
                }
                Spacer(Modifier.height(Space.md))
                Text(d.title.ifBlank { hit.displayTitle }, style = MaterialTheme.typography.titleLarge)
                Spacer(Modifier.height(Space.md))
                SelectionContainer {
                    Text(d.text.ifBlank { stringResource(Res.string.kn_no_text) }, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.widthIn(max = 760.dp))
                }
                if (d.truncated) Text(stringResource(Res.string.kn_cut_doc), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary, modifier = Modifier.padding(top = Space.md))
                Spacer(Modifier.height(Space.xxl))
            }
        }
    }
}
