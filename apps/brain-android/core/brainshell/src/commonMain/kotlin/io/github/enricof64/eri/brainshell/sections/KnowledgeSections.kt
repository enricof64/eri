package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.shared.model.FileHit
import io.github.enricof64.eri.shared.model.WikiHit
import io.github.enricof64.eri.shared.model.WikiNotebook
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainListRow
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

/** A detail page inside a section: a back arrow and its title, then [content] (scrolls). */
@Composable
internal fun DetailPage(title: String, onBack: () -> Unit, content: @Composable () -> Unit) {
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().height(52.dp).padding(horizontal = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.shell_back), tint = BrainTheme.colors.t1) }
            Text(title, style = BrainType.cardTitle, color = BrainTheme.colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = Space.sm)) { content() }
    }
}

/** The search box of a section: waits 400 ms after the last key, then [onQuery] runs. */
@Composable
internal fun DebouncedSearch(placeholder: String, onQuery: (String) -> Unit, modifier: Modifier = Modifier) {
    var q by remember { mutableStateOf("") }
    LaunchedEffect(q) {
        if (q.isNotBlank()) delay(400)
        onQuery(q.trim())
    }
    BrainSearchField(q, { q = it }, placeholder, modifier.padding(horizontal = 16.dp).padding(bottom = 8.dp))
}

private fun initials(label: String): String = label.split(' ', '(').filter { it.isNotBlank() && it[0].isLetter() }.take(2).joinToString("") { it.first().uppercase() }.ifBlank { "?" }

@Composable
private fun Avatar(label: String) {
    val c = BrainTheme.colors
    Box(Modifier.size(40.dp).clip(CircleShape).background(c.s2), contentAlignment = Alignment.Center) {
        Text(initials(label), style = BrainType.label, color = c.t1)
    }
}

// ── Contatti ────────────────────────────────────────────────────────────────

@Composable
fun ContactsSection(backend: SectionsBackend) {
    val scope = rememberCoroutineScope()
    val search = remember(backend) { SearchLoader(scope) { backend.contacts(it) } }
    val load by search.loader.state.collectAsState()
    var open by remember { mutableStateOf<ContactSummary?>(null) }
    val sel = open
    if (sel != null) { ContactDetailPage(backend, sel) { open = null }; return }
    SectionFrame(stringResource(Res.string.sec_contacts_title)) {
        Column(Modifier.fillMaxSize()) {
            DebouncedSearch(stringResource(Res.string.sec_contacts_search), search::search)
            Box(Modifier.weight(1f)) {
                LoadBox(load, search.loader::refresh) { items ->
                    if (items.isEmpty()) EmptyText(stringResource(Res.string.sec_contacts_empty))
                    else LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = Space.xxl)) {
                        items(items, key = { it.id }) { c ->
                            BrainListRow(c.label, meta = c.subtitle, leading = { Avatar(c.label) }, onClick = { open = c })
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ContactDetailPage(backend: SectionsBackend, c: ContactSummary, onBack: () -> Unit) {
    val scope = rememberCoroutineScope()
    val loader = remember(c.id) { Loader(scope) { backend.contact(c.id) } }
    val load by loader.state.collectAsState()
    LaunchedEffect(loader) { loader.refresh() }
    val t = BrainTheme.colors
    DetailPage(c.label, onBack) {
        Text(c.label, style = BrainType.screenTitle, color = t.t1)
        c.subtitle?.let { Text(it, style = BrainType.bodySmall, color = t.t2, modifier = Modifier.padding(top = 4.dp)) }
        Spacer(Modifier.height(Space.lg))
        when (val l = load) {
            is Load.Loading -> Text(stringResource(Res.string.sec_loading), style = BrainType.bodySmall, color = t.t3)
            is Load.Failed -> Text(stringResource(Res.string.sec_error_title), style = BrainType.bodySmall, color = t.rose)
            is Load.Loaded -> {
                val d = l.value
                d.birthdate?.let { Text(stringResource(Res.string.sec_contacts_birthday, shortDate(it)), style = BrainType.body, color = t.t1) }
                d.fields.filter { !it.value.isNullOrBlank() }.forEach { f ->
                    Row(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        Text(f.label.ifBlank { f.type }, style = BrainType.meta, color = t.t3, modifier = Modifier.weight(0.4f))
                        Text(f.value.orEmpty(), style = BrainType.body, color = t.t1, modifier = Modifier.weight(0.6f))
                    }
                }
                if (d.notes.isNotEmpty()) {
                    Spacer(Modifier.height(Space.lg))
                    Overline(stringResource(Res.string.sec_contacts_notes))
                    d.notes.take(8).forEach { n -> BrainCard(Modifier.padding(top = 8.dp)) { Text(n.body.orEmpty(), style = BrainType.bodySmall, color = t.t1) } }
                }
            }
        }
    }
}

// ── Documenti ───────────────────────────────────────────────────────────────

@Composable
fun FilesSection(backend: SectionsBackend) {
    val scope = rememberCoroutineScope()
    val search = remember(backend) { SearchLoader(scope) { q -> if (q.isBlank()) emptyList() else backend.files(q).results } }
    val load by search.loader.state.collectAsState()
    var open by remember { mutableStateOf<FileHit?>(null) }
    val sel = open
    if (sel != null) { FileDetailPage(backend, sel) { open = null }; return }
    SectionFrame(stringResource(Res.string.sec_files_title)) {
        Column(Modifier.fillMaxSize()) {
            DebouncedSearch(stringResource(Res.string.sec_files_search), search::search)
            Box(Modifier.weight(1f)) {
                LoadBox(load, search.loader::refresh) { items ->
                    if (items.isEmpty()) EmptyText(stringResource(Res.string.sec_files_empty))
                    else LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = Space.xxl)) {
                        items(items, key = { it.docId }) { h ->
                            BrainListRow(
                                h.displayTitle,
                                meta = listOfNotNull(h.source, h.snippet.take(90).takeIf { it.isNotBlank() }).joinToString(" · "),
                                leading = { Icon(Icons.Rounded.Description, null, tint = BrainTheme.colors.t2) },
                                onClick = { open = h },
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun FileDetailPage(backend: SectionsBackend, h: FileHit, onBack: () -> Unit) {
    val scope = rememberCoroutineScope()
    val loader = remember(h.docId) { Loader(scope) { backend.file(h.docId, h.source) } }
    val load by loader.state.collectAsState()
    LaunchedEffect(loader) { loader.refresh() }
    val t = BrainTheme.colors
    DetailPage(h.displayTitle, onBack) {
        Text(h.displayTitle, style = BrainType.screenTitle, color = t.t1)
        h.source?.let { Text(it, style = BrainType.meta, color = t.t3, modifier = Modifier.padding(top = 4.dp)) }
        Spacer(Modifier.height(Space.lg))
        when (val l = load) {
            is Load.Loading -> Text(stringResource(Res.string.sec_loading), style = BrainType.bodySmall, color = t.t3)
            is Load.Failed -> Text(stringResource(Res.string.sec_error_title), style = BrainType.bodySmall, color = t.rose)
            is Load.Loaded -> {
                SelectionContainer { Text(l.value.text.ifBlank { h.snippet }, style = BrainType.bodySmall, color = t.t1) }
                if (l.value.truncated) Text(stringResource(Res.string.sec_truncated), style = BrainType.meta, color = t.t3, modifier = Modifier.padding(top = 8.dp))
            }
        }
    }
}

// ── Wiki ────────────────────────────────────────────────────────────────────

@Composable
fun WikiSection(backend: SectionsBackend) {
    val scope = rememberCoroutineScope()
    var notebook by remember { mutableStateOf<WikiNotebook?>(null) }
    var path by remember { mutableStateOf("/") }
    var doc by remember { mutableStateOf<String?>(null) }
    var docTitle by remember { mutableStateOf("") }
    val search = remember(backend) { SearchLoader(scope) { q -> if (q.isBlank()) emptyList() else backend.wikiSearch(q).results } }
    val hits by search.loader.state.collectAsState()
    val books = remember(backend) { Loader(scope) { backend.wikiNotebooks() } }
    val booksLoad by books.state.collectAsState()
    LaunchedEffect(books) { books.refresh() }
    val nb = notebook
    val docs = remember(nb?.id, path) { Loader(scope) { nb?.let { backend.wikiDocs(it.id, path).docs }.orEmpty() } }
    val docsLoad by docs.state.collectAsState()
    LaunchedEffect(docs) { if (nb != null) docs.refresh() }
    val openDoc = doc
    if (openDoc != null) { WikiDocPage(backend, openDoc, docTitle) { doc = null }; return }
    var searching by remember { mutableStateOf(false) }
    SectionFrame(stringResource(Res.string.sec_wiki_title)) {
        Column(Modifier.fillMaxSize()) {
            DebouncedSearch(stringResource(Res.string.sec_wiki_search), { searching = it.isNotBlank(); search.search(it) })
            if (searching) {
                LoadBox(hits, search.loader::refresh) { list ->
                    if (list.isEmpty()) EmptyText(stringResource(Res.string.sec_wiki_empty))
                    else LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = Space.xxl)) {
                        items(list, key = { it.id }) { h: WikiHit ->
                            BrainListRow(h.title.ifBlank { h.hpath }, meta = listOfNotNull(h.notebookName, h.snippet.take(90).takeIf { it.isNotBlank() }).joinToString(" · "),
                                leading = { Icon(Icons.Rounded.Description, null, tint = BrainTheme.colors.t2) }, onClick = { doc = h.id; docTitle = h.title })
                        }
                    }
                }
            } else if (nb == null) {
                LoadBox(booksLoad, books::refresh) { list ->
                    if (list.isEmpty()) EmptyText(stringResource(Res.string.sec_wiki_empty))
                    else LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = Space.xxl)) {
                        items(list, key = { it.id }) { b ->
                            BrainListRow(b.name.ifBlank { b.id }, leading = { Icon(Icons.Rounded.Folder, null, tint = BrainTheme.colors.t2) },
                                trailing = { Icon(Icons.Rounded.ChevronRight, null, tint = BrainTheme.colors.t3) }, onClick = { notebook = b; path = "/" })
                        }
                    }
                }
            } else {
                Row(Modifier.fillMaxWidth().clickable { if (path == "/") notebook = null else path = path.trimEnd('/').substringBeforeLast('/', "/").ifBlank { "/" } }.padding(horizontal = 20.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.AutoMirrored.Rounded.ArrowBack, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.size(8.dp))
                    Text(nb.name + if (path != "/") " " + path else "", style = BrainType.label, color = BrainTheme.colors.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                Box(Modifier.weight(1f)) {
                    LoadBox(docsLoad, docs::refresh) { list ->
                        if (list.isEmpty()) EmptyText(stringResource(Res.string.sec_wiki_empty))
                        else LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = Space.xxl)) {
                            items(list, key = { it.id }) { d ->
                                BrainListRow(
                                    d.name.ifBlank { d.id },
                                    leading = { Icon(if (d.children > 0) Icons.Rounded.Folder else Icons.Rounded.Description, null, tint = BrainTheme.colors.t2) },
                                    trailing = if (d.children > 0) ({ Icon(Icons.Rounded.ChevronRight, null, tint = BrainTheme.colors.t3) }) else null,
                                    onClick = { if (d.children > 0) path = d.path else { doc = d.id; docTitle = d.name } },
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun WikiDocPage(backend: SectionsBackend, id: String, title: String, onBack: () -> Unit) {
    val scope = rememberCoroutineScope()
    val loader = remember(id) { Loader(scope) { backend.wikiDoc(id) } }
    val load by loader.state.collectAsState()
    LaunchedEffect(loader) { loader.refresh() }
    val t = BrainTheme.colors
    DetailPage(title, onBack) {
        when (val l = load) {
            is Load.Loading -> Text(stringResource(Res.string.sec_loading), style = BrainType.bodySmall, color = t.t3)
            is Load.Failed -> Text(stringResource(Res.string.sec_error_title), style = BrainType.bodySmall, color = t.rose)
            is Load.Loaded -> {
                Text(l.value.title.ifBlank { title }, style = BrainType.screenTitle, color = t.t1)
                Spacer(Modifier.height(Space.md))
                SelectionContainer { Text(l.value.body, style = BrainType.bodySmall, color = t.t1) }
            }
        }
    }
}
