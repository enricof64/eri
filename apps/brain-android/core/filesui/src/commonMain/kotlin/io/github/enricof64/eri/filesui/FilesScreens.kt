// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Description
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.PushPin
import androidx.compose.material.icons.filled.People
import androidx.compose.material.icons.outlined.PushPin
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.collectAsState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.BrowseController
import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FileKinds
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesLoad
import io.github.enricof64.eri.files.FilesOffline
import io.github.enricof64.eri.files.PreviewContent
import io.github.enricof64.eri.files.PreviewKind
import io.github.enricof64.eri.files.PreviewLoader
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.SpaceRole
import io.github.enricof64.eri.filesui.resources.*
import io.github.enricof64.eri.ui.components.FileBrowserBackHandler
import io.github.enricof64.eri.ui.components.MarkdownText
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.decodeToImageBitmap
import org.jetbrains.compose.resources.stringResource

/** A file opened for viewing, with the files of its folder it can swipe through. */
data class PreviewRequest(val space: String, val files: List<Entry>, val index: Int)

private enum class Tab { FILES, SEARCH, SHARED }

/** ERI Files: File · Cerca · Condivisi (boards 1, 3, 4 of the F5 plan). "Add" is not a tab; it comes with the write path (S2). */
@Composable
fun FilesRoot(env: FilesEnv) {
    var tab by remember { mutableStateOf(Tab.FILES) }
    var preview by remember { mutableStateOf<PreviewRequest?>(null) }
    val ctl = remember(env) { BrowseController(env.repo, env.pins, env.nowMs) }
    Box(Modifier.fillMaxSize()) {
        Scaffold(
            containerColor = MaterialTheme.colorScheme.background,
            bottomBar = {
                NavigationBar {
                    NavigationBarItem(tab == Tab.FILES, { tab = Tab.FILES }, { Icon(Icons.Default.Folder, null) }, label = { Text(stringResource(Res.string.tab_files)) })
                    NavigationBarItem(tab == Tab.SEARCH, { tab = Tab.SEARCH }, { Icon(Icons.Default.Search, null) }, label = { Text(stringResource(Res.string.tab_search)) })
                    NavigationBarItem(tab == Tab.SHARED, { tab = Tab.SHARED }, { Icon(Icons.Default.People, null) }, label = { Text(stringResource(Res.string.tab_shared)) })
                }
            },
        ) { pad ->
            Column(Modifier.padding(pad).fillMaxSize()) {
                if (env.demo) Banner(stringResource(Res.string.demo_banner))
                when (tab) {
                    Tab.FILES -> FilesTab(env, ctl) { preview = it }
                    Tab.SEARCH -> SearchTab(env) { preview = it }
                    Tab.SHARED -> SharedTab(env) { space -> tab = Tab.FILES; ctl.pendingSpace = space }
                }
            }
        }
        preview?.let { PreviewScreen(env, it) { preview = null } }
    }
}

@Composable
private fun Banner(text: String) {
    Text(
        text, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSecondaryContainer,
        modifier = Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.secondaryContainer).padding(horizontal = 16.dp, vertical = 8.dp),
    )
}

@Composable
private fun offlineText(o: FilesOffline): String {
    val a = FilesFormat.age(o.ageMs)
    val age = when (a.unit) {
        FilesFormat.Unit.NOW -> stringResource(Res.string.age_now)
        FilesFormat.Unit.MINUTES -> stringResource(Res.string.age_minutes, a.n)
        FilesFormat.Unit.HOURS -> stringResource(Res.string.age_hours, a.n)
        FilesFormat.Unit.DAYS -> stringResource(Res.string.age_days, a.n)
    }
    return stringResource(Res.string.offline_banner, age)
}

@Composable
private fun ErrorBox(e: FilesError, onRetry: (() -> Unit)?) {
    Column(Modifier.fillMaxWidth().padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(errorTextResource(e)), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
        if (onRetry != null && e.retry != io.github.enricof64.eri.files.Retry.NEVER) OutlinedButton(onRetry) { Text(stringResource(Res.string.retry)) }
    }
}

// ---------------------------------------------------------------------------------------------- board 1: browse

@Composable
private fun FilesTab(env: FilesEnv, ctl: BrowseController, open: (PreviewRequest) -> Unit) {
    val scope = rememberCoroutineScope()
    val state by ctl.state.collectAsState()
    var spaces by remember { mutableStateOf<FilesLoad<List<Space>>?>(null) }
    var reload by remember { mutableStateOf(0) }
    LaunchedEffect(env, reload) { spaces = env.repo.spaces() }
    val pending = ctl.pendingSpace
    LaunchedEffect(pending, spaces) {
        val s = (spaces as? FilesLoad.Ready)?.data?.firstOrNull { it.name == pending } ?: return@LaunchedEffect
        ctl.pendingSpace = null
        ctl.openSpace(s)
    }
    FileBrowserBackHandler(enabled = state.crumbs.isNotEmpty()) { scope.launch { if (!ctl.back()) ctl.closeAll() } }

    if (state.crumbs.isEmpty()) {
        SpacesList(spaces, { reload++ }) { s -> scope.launch { ctl.openSpace(s) } }
        return
    }
    val crumb = state.crumbs.last()
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton({ scope.launch { if (!ctl.back()) ctl.closeAll() } }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(Res.string.back)) }
            Column(Modifier.weight(1f)) {
                Text(crumb.title, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (crumb.path.isNotEmpty()) Text(crumb.path, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
        state.offline?.let { Banner(offlineText(it)) }
        state.error?.let { ErrorBox(it) { scope.launch { ctl.refresh() } } }
        if (state.loading && state.entries.isEmpty()) LinearProgressIndicator(Modifier.fillMaxWidth())
        if (!state.loading && state.error == null && state.entries.isEmpty()) {
            Text(stringResource(Res.string.folder_empty), Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 16.dp)) {
            items(state.entries, key = { it.item.id }) { e ->
                EntryRow(e, pinned = e.item.id in state.pinned, onClick = {
                    if (e.item.isDir) scope.launch { ctl.open(e) }
                    else {
                        val files = FileKinds.swipeSet(state.entries)
                        open(PreviewRequest(crumb.space, files, files.indexOfFirst { it.item.id == e.item.id }.coerceAtLeast(0)))
                    }
                }, onPin = {
                    ctl.togglePin(e, crumb.space)
                    if (e.item.id in ctl.state.value.pinned) scope.launch { runCatching { env.local.fetch(env.backend, crumb.space, e.item) {} } }
                    else env.local.forget(crumb.space, e.item.id)
                })
            }
            if (state.next != null) item { TextButton({ scope.launch { ctl.more() } }, Modifier.padding(8.dp)) { Text(stringResource(Res.string.load_more)) } }
        }
    }
}

@Composable
private fun SpacesList(load: FilesLoad<List<Space>>?, retry: () -> Unit, open: (Space) -> Unit) {
    when (load) {
        null -> LinearProgressIndicator(Modifier.fillMaxWidth())
        is FilesLoad.Failed -> ErrorBox(load.error, retry)
        is FilesLoad.Ready -> Column {
            load.offline?.let { Banner(offlineText(it)) }
            Text(stringResource(Res.string.spaces_title), style = MaterialTheme.typography.titleLarge, modifier = Modifier.padding(16.dp))
            LazyColumn {
                items(load.data, key = { it.name }) { s ->
                    ListItem(
                        headlineContent = { Text(s.name) },
                        supportingContent = { Text(roleText(s.spaceRole)) },
                        leadingContent = { Icon(Icons.Default.Folder, null) },
                        modifier = Modifier.clickable { open(s) },
                    )
                }
            }
        }
    }
}

@Composable
private fun roleText(r: SpaceRole) = stringResource(when (r) { SpaceRole.OWNER -> Res.string.role_owner; SpaceRole.WRITE -> Res.string.role_write; SpaceRole.READ -> Res.string.role_read })

@Composable
private fun EntryRow(e: Entry, pinned: Boolean, onClick: () -> Unit, onPin: () -> Unit) {
    val sub = if (e.item.isDir) "" else FilesFormat.size(e.item.size) + (FilesFormat.date(e.item.mtime).let { if (it.isEmpty()) "" else " · $it" })
    ListItem(
        headlineContent = { Text(e.item.name, maxLines = 1, overflow = TextOverflow.Ellipsis) },
        supportingContent = if (sub.isNotEmpty()) ({ Text(sub) }) else null,
        leadingContent = { Icon(if (e.item.isDir) Icons.Default.Folder else Icons.Default.Description, null) },
        trailingContent = if (!e.item.isDir) ({
            IconButton(onPin) {
                Icon(if (pinned) Icons.Filled.PushPin else Icons.Outlined.PushPin, stringResource(if (pinned) Res.string.unpin else Res.string.pin))
            }
        }) else null,
        modifier = Modifier.clickable(onClick = onClick),
    )
}

// ---------------------------------------------------------------------------------------------- board 3: search

@Composable
private fun SearchTab(env: FilesEnv, open: (PreviewRequest) -> Unit) {
    var q by remember { mutableStateOf("") }
    val result by produceState<FilesLoad<List<Entry>>?>(null, q, env) {
        if (q.isBlank()) { value = null; return@produceState }
        delay(300)
        value = env.repo.search(q)
    }
    Column(Modifier.fillMaxSize()) {
        OutlinedTextField(
            q, { q = it }, singleLine = true, label = { Text(stringResource(Res.string.search_hint)) },
            modifier = Modifier.fillMaxWidth().padding(16.dp),
        )
        when (val r = result) {
            null -> if (q.isBlank()) Text(stringResource(Res.string.search_start), Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) else LinearProgressIndicator(Modifier.fillMaxWidth())
            is FilesLoad.Failed -> ErrorBox(r.error, null)
            is FilesLoad.Ready -> {
                r.offline?.let { Banner(offlineText(it)) }
                if (r.data.isEmpty()) Text(stringResource(Res.string.search_empty), Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
                LazyColumn {
                    items(r.data, key = { (it.item.space ?: "") + "/" + it.item.id }) { e ->
                        ListItem(
                            headlineContent = { Text(e.item.name, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                            supportingContent = { Text(e.path, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                            leadingContent = { Icon(if (e.item.isDir) Icons.Default.Folder else Icons.Default.Description, null) },
                            modifier = Modifier.clickable(enabled = !e.item.isDir) {
                                val files = r.data.filter { !it.item.isDir && it.item.space == e.item.space }
                                open(PreviewRequest(e.item.space.orEmpty(), files, files.indexOfFirst { it.item.id == e.item.id }.coerceAtLeast(0)))
                            },
                        )
                    }
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------------------------- shared

@Composable
private fun SharedTab(env: FilesEnv, openSpace: (String) -> Unit) {
    val spaces by produceState<FilesLoad<List<Space>>?>(null, env) { value = env.repo.spaces() }
    when (val s = spaces) {
        null -> LinearProgressIndicator(Modifier.fillMaxWidth())
        is FilesLoad.Failed -> ErrorBox(s.error, null)
        is FilesLoad.Ready -> {
            val shared = s.data.filter { it.spaceRole != SpaceRole.OWNER }
            Column {
                Text(stringResource(Res.string.shared_note), Modifier.padding(16.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (shared.isEmpty()) Text(stringResource(Res.string.shared_empty), Modifier.padding(horizontal = 16.dp))
                LazyColumn {
                    items(shared, key = { it.name }) { sp ->
                        ListItem(
                            headlineContent = { Text(sp.name) }, supportingContent = { Text(roleText(sp.spaceRole)) },
                            leadingContent = { Icon(Icons.Default.People, null) }, modifier = Modifier.clickable { openSpace(sp.name) },
                        )
                    }
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------------------------- board 4: preview

private sealed interface PageState {
    data class Loading(val progress: Float?) : PageState
    data class Image(val bitmap: ImageBitmap) : PageState
    data class Text(val text: String, val markdown: Boolean, val truncated: Boolean) : PageState
    data class Office(val doc: OfficeDoc) : PageState
    data class Local(val kind: PreviewKind, val handle: String) : PageState
    /** No renderer here: the details card, with the actions. */
    data class Details(val kind: PreviewKind, val handle: String?) : PageState
    data class Failed(val error: FilesError) : PageState
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun PreviewScreen(env: FilesEnv, req: PreviewRequest, close: () -> Unit) {
    FileBrowserBackHandler(true, close)
    val pager = rememberPagerState(req.index) { req.files.size }
    val current = req.files.getOrNull(pager.currentPage)?.item
    val scope = rememberCoroutineScope()
    var pinTick by remember { mutableStateOf(0) }
    val pinned = remember(pinTick, current) { current != null && env.pins.all().any { it.space == req.space && it.itemId == current.id } }
    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(Modifier.fillMaxSize()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(close) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(Res.string.close)) }
                Text(current?.name.orEmpty(), Modifier.weight(1f), style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (current != null) IconButton({
                    val e = req.files[pager.currentPage]
                    val had = env.pins.all().any { it.space == req.space && it.itemId == current.id }
                    if (had) { env.pins.remove(req.space, current.id); env.local.forget(req.space, current.id) }
                    else {
                        env.pins.put(io.github.enricof64.eri.files.Pin(req.space, current.id, e.path, current.etag, current.size, env.nowMs()))
                        scope.launch { runCatching { env.local.fetch(env.backend, req.space, current) {} } }
                    }
                    pinTick++
                }) { Icon(if (pinned) Icons.Filled.PushPin else Icons.Outlined.PushPin, stringResource(if (pinned) Res.string.unpin else Res.string.pin)) }
            }
            HorizontalPager(pager, Modifier.fillMaxSize(), beyondViewportPageCount = 0, key = { req.files[it].item.id }) { page ->
                PreviewPage(env, req.space, req.files[page])
            }
        }
    }
}

@Composable
private fun PreviewPage(env: FilesEnv, space: String, entry: Entry) {
    val item = entry.item
    var attempt by remember { mutableStateOf(0) }
    var progress by remember { mutableStateOf<Float?>(null) }
    val state by produceState<PageState>(PageState.Loading(null), item.id, item.etag, attempt) {
        value = PageState.Loading(null)
        value = try {
            when (val c = PreviewLoader.load(env.backend, space, item)) {
                is PreviewContent.ServerImage -> runCatching { PageState.Image(c.jpeg.decodeToImageBitmap()) }.getOrElse { localOrDetails(env, space, item, PreviewKind.IMAGE) { progress = it } }
                is PreviewContent.Text -> PageState.Text(c.text, c.markdown, c.truncated)
                is PreviewContent.Office -> OfficeBlocks.parse(c.json).let { if (it.blocks.isEmpty()) PageState.Details(PreviewKind.OFFICE, null) else PageState.Office(it) }
                is PreviewContent.LocalFile -> localOrDetails(env, space, item, c.kind) { progress = it }
                PreviewContent.Unknown -> PageState.Details(PreviewKind.UNKNOWN, null)
            }
        } catch (e: FilesError) {
            PageState.Failed(e)
        }
    }
    Box(Modifier.fillMaxSize()) {
        when (val s = state) {
            is PageState.Loading -> Column(Modifier.align(Alignment.Center).padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                val p = progress
                if (p != null) { LinearProgressIndicator(progress = { p }, Modifier.fillMaxWidth()); Text(stringResource(Res.string.preview_download, (p * 100).toInt())) }
                else { LinearProgressIndicator(Modifier.fillMaxWidth()); Text(stringResource(Res.string.preview_loading)) }
            }
            is PageState.Image -> Image(s.bitmap, item.name, Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
            is PageState.Text -> Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp)) {
                if (s.truncated) Text(stringResource(Res.string.preview_truncated), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (s.markdown) MarkdownText(s.text) else SelectionContainer { Text(s.text, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall) }
            }
            is PageState.Office -> OfficeView(s.doc)
            is PageState.Local -> env.local.View(s.kind, s.handle, item.name, Modifier.fillMaxSize())
            is PageState.Details -> DetailsCard(env, space, entry, s.handle)
            is PageState.Failed -> ErrorBox(s.error) { attempt++ }
        }
    }
}

/** The original on disk when the platform can draw this kind; otherwise the details card. A real failure (network) propagates. */
private suspend fun localOrDetails(env: FilesEnv, space: String, item: FileItem, kind: PreviewKind, progress: (Float) -> Unit): PageState {
    if (!env.local.canShow(kind)) return PageState.Details(kind, null)
    val handle = try { env.local.fetch(env.backend, space, item, progress) } catch (e: FilesError.Unsupported) { return PageState.Details(kind, null) }
    return PageState.Local(kind, handle)
}

@Composable
private fun DetailsCard(env: FilesEnv, space: String, entry: Entry, handle: String?) {
    val item = entry.item
    var h by remember(item.id, item.etag) { mutableStateOf(handle) }
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxSize().padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        Icon(Icons.Default.Description, null, Modifier.size(96.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(item.name, style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(top = 16.dp))
        Text(stringResource(Res.string.preview_cannot), color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 4.dp))
        Text(stringResource(Res.string.preview_unknown_hint), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Column(Modifier.padding(top = 24.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Detail(stringResource(Res.string.details_size), FilesFormat.size(item.size))
            FilesFormat.date(item.mtime).takeIf { it.isNotEmpty() }?.let { Detail(stringResource(Res.string.details_modified), it) }
            Detail(stringResource(Res.string.details_path), entry.path)
        }
        // Secondary actions: need the original on disk. Offered only when the platform can hold local files.
        Row(Modifier.padding(top = 24.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            if (env.local !== NoLocalFiles) {
                fun withFile(act: (String) -> Unit) = scope.launch {
                    val ok = h ?: runCatching { env.local.fetch(env.backend, space, item) {} }.getOrNull()
                    h = ok; if (ok != null) act(ok)
                }
                Button({ withFile { env.local.share(it, item.name) } }) { Text(stringResource(Res.string.share)) }
                OutlinedButton({ withFile { env.local.openWith(it, item.name) } }) { Text(stringResource(Res.string.open_with)) }
            }
        }
    }
}

@Composable
private fun Detail(k: String, v: String) {
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(k, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(v, style = MaterialTheme.typography.bodyMedium)
    }
}

@Composable
private fun OfficeView(doc: OfficeDoc) {
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (doc.truncated) item { Text(stringResource(Res.string.preview_truncated), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant) }
        items(doc.blocks.size) { i ->
            when (val b = doc.blocks[i]) {
                is OfficeBlock.Heading -> Text(b.text, style = if (b.level <= 1) MaterialTheme.typography.headlineSmall else MaterialTheme.typography.titleMedium)
                is OfficeBlock.Para -> Text(b.text, style = MaterialTheme.typography.bodyMedium)
                is OfficeBlock.Item -> Text("•  " + b.text, style = MaterialTheme.typography.bodyMedium)
                is OfficeBlock.Slide -> Text("— ${b.n} —", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                OfficeBlock.Image -> Text("▢", color = MaterialTheme.colorScheme.onSurfaceVariant)
                is OfficeBlock.Table -> Column(Modifier.horizontalScroll(rememberScrollState())) {
                    if (b.name.isNotEmpty()) Text(b.name, style = MaterialTheme.typography.titleSmall)
                    for (r in b.rows) Row { for (c in r) Text(c, Modifier.padding(end = 16.dp), style = MaterialTheme.typography.bodySmall) }
                }
            }
        }
    }
}
