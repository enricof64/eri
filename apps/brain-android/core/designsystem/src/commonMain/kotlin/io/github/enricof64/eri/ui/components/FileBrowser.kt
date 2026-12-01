// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.history.CodeFileEntry
import io.github.enricof64.eri.shared.history.CodeFileList
import io.github.enricof64.eri.shared.history.CodeFiles
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

/** The words of [FileBrowser] (the apps keep their strings in their own resources). */
data class FileBrowserLabels(
    val root: String,
    val up: String,
    val empty: String,
    val loading: String,
    val noFolder: String,
    val truncated: String,
    val locked: String,
    val ignored: String,
    val download: String,
    val downloading: String,
    val close: String,
    val tooLarge: String,
    val hint: String,
    val textCut: String,
    val markdown: ChatMarkdownLabels,
)

/** Text shown at most (a 1 MB file in one Text is slow on a phone; «Scarica» has the rest). */
private const val TEXT_SHOWN = 200_000

/**
 * SPEC §147: the read-only file browser of a project's local folder or of an
 * ERI Code session's workspace — breadcrumb, the folder's entries (secrets
 * locked, `.gitignore`d dimmed), a preview (text in monospace, markdown
 * rendered, images inline) and «Scarica». Fills its space with its own list:
 * do not put it inside another lazy list. [key] identifies the tree (a new key
 * starts again at its root).
 */
@Composable
fun FileBrowser(
    key: Any,
    rootName: String,
    labels: FileBrowserLabels,
    load: suspend (path: String, folder: String?) -> CodeFileList,
    preview: suspend (entry: CodeFileEntry, folder: String?) -> ByteArray,
    download: suspend (entry: CodeFileEntry, folder: String?) -> Unit,
    errorText: (Throwable) -> String,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    var path by remember(key) { mutableStateOf("") }
    var folder by remember(key) { mutableStateOf<String?>(null) }
    var data by remember(key) { mutableStateOf<CodeFileList?>(null) }
    var error by remember(key) { mutableStateOf<String?>(null) }
    var loading by remember(key) { mutableStateOf(true) }
    var reload by remember(key) { mutableIntStateOf(0) }
    var open by remember(key) { mutableStateOf<CodeFileEntry?>(null) }

    LaunchedEffect(key, path, folder, reload) {
        loading = true
        try {
            val d = load(path, folder)
            data = d; error = null
            if (folder == null && d.folder != null) folder = d.folder
        } catch (e: CancellationException) {
            throw e
        } catch (e: Throwable) {
            error = errorText(e)
        }
        loading = false
    }

    val shown = open
    if (shown != null) {
        FileBrowserBackHandler(true) { open = null }
        FilePreview(shown, folder, labels, preview, download, errorText, onClose = { open = null }, modifier = modifier)
        return
    }
    FileBrowserBackHandler(enabled = path.isNotEmpty()) { path = CodeFiles.parent(path) }

    Column(modifier.fillMaxSize()) {
        val d = data
        val folders = d?.folders.orEmpty()
        if (folders.size > 1) {
            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 4.dp),
                horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                folders.forEach { f ->
                    BrainChip(f, selected = f == folder, onClick = { folder = f; path = "" })
                }
            }
        }
        // breadcrumb
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically) {
            val cs = CodeFiles.crumbs(path, rootName.ifBlank { d?.folder ?: labels.root })
            cs.forEachIndexed { i, (name, p) ->
                if (i > 0) Text(" / ", style = BrainType.mono, color = c.t3)
                val here = i == cs.lastIndex
                Text(name, style = BrainType.mono, color = if (here) c.t1 else c.t2,
                    modifier = if (here) Modifier else Modifier.clickable { path = p }.padding(vertical = 6.dp))
            }
            Spacer(Modifier.width(12.dp))
            TextButton(onClick = { reload++ }) { Text("↻") }
        }
        HorizontalDivider(thickness = 1.dp, color = c.line)
        when {
            loading && d == null -> Note(labels.loading)
            error != null -> Note(error!!, rose = true)
            d != null && d.noFolder -> Note(labels.noFolder)
            else -> {
                val list = CodeFiles.sorted(d?.entries.orEmpty())
                LazyColumn(Modifier.weight(1f).fillMaxWidth()) {
                    if (path.isNotEmpty()) item {
                        EntryRow("↰", labels.up, "", dim = false, enabled = true) { path = CodeFiles.parent(path) }
                    }
                    if (list.isEmpty()) item { Note(labels.empty) }
                    items(list, key = { it.path }) { e ->
                        val icon = if (e.locked) "🔒" else if (e.isDir) "📁" else "📄"
                        val meta = when {
                            e.locked -> labels.locked
                            e.ignored -> labels.ignored
                            e.isDir -> ""
                            else -> CodeFiles.size(e.size)
                        }
                        EntryRow(icon, e.name + if (e.link) " ↪" else "", meta, dim = e.ignored, enabled = !e.locked) {
                            if (e.isDir) path = e.path else open = e
                        }
                    }
                    if (d?.truncated == true) item { Note(labels.truncated) }
                    item { Note(labels.hint) }
                }
            }
        }
    }
}

@Composable
private fun EntryRow(icon: String, title: String, meta: String, dim: Boolean, enabled: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(enabled = enabled, onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 10.dp).alpha(if (dim) 0.55f else 1f),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        FileEntryGlyph(icon)
        Text(title, style = BrainType.body, color = if (enabled) c.t1 else c.t3, modifier = Modifier.weight(1f),
            maxLines = 2, overflow = TextOverflow.Ellipsis)
        if (meta.isNotEmpty()) Text(meta, style = BrainType.meta, color = c.t3, maxLines = 1)
    }
    HorizontalDivider(Modifier.padding(horizontal = 16.dp), thickness = 1.dp, color = c.line)
}

@Composable
private fun Note(text: String, rose: Boolean = false) {
    val c = BrainTheme.colors
    Text(text, style = BrainType.meta, color = if (rose) c.rose else c.t3, modifier = Modifier.padding(16.dp))
}

private sealed interface Loaded {
    data object Busy : Loaded
    data class Image(val bytes: ByteArray) : Loaded
    data class Text(val text: String, val cut: Boolean) : Loaded
    data class Failed(val message: String) : Loaded
}

@Composable
private fun FilePreview(
    e: CodeFileEntry,
    folder: String?,
    labels: FileBrowserLabels,
    preview: suspend (CodeFileEntry, String?) -> ByteArray,
    download: suspend (CodeFileEntry, String?) -> Unit,
    errorText: (Throwable) -> String,
    onClose: () -> Unit,
    modifier: Modifier,
) {
    val c = BrainTheme.colors
    val scope = rememberCoroutineScope()
    val kind = CodeFiles.preview(e)
    var state by remember(e.path) { mutableStateOf<Loaded>(Loaded.Busy) }
    var saving by remember(e.path) { mutableStateOf(false) }
    LaunchedEffect(e.path) {
        state = when (kind) {
            CodeFiles.Preview.LOCKED -> Loaded.Failed(labels.locked)
            CodeFiles.Preview.LARGE -> Loaded.Failed(labels.tooLarge)
            else -> try {
                val b = preview(e, folder)
                if (kind == CodeFiles.Preview.IMAGE) Loaded.Image(b)
                else b.decodeToString().let { Loaded.Text(it.take(TEXT_SHOWN), it.length > TEXT_SHOWN) }
            } catch (x: CancellationException) {
                throw x
            } catch (x: Throwable) {
                Loaded.Failed(errorText(x))
            }
        }
    }
    Column(modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(e.name, style = BrainType.body, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                Text(CodeFiles.size(e.size), style = BrainType.meta, color = c.t3)
            }
            if (kind != CodeFiles.Preview.LOCKED) {
                BrainButton(if (saving) labels.downloading else labels.download, {
                    if (!saving) scope.launch {
                        saving = true
                        try { download(e, folder) } finally { saving = false }
                    }
                }, filled = true, height = 40.dp)
            }
            TextButton(onClick = onClose) { Text(labels.close) }
        }
        HorizontalDivider(thickness = 1.dp, color = c.line)
        when (val s = state) {
            Loaded.Busy -> Note(labels.loading)
            is Loaded.Failed -> Note(s.message)
            is Loaded.Image -> {
                val bmp = remember(s) { runCatching { decodeFileImage(s.bytes) }.getOrNull() }
                if (bmp == null) Note(labels.tooLarge)
                else Image(bmp, e.name, contentScale = ContentScale.Fit,
                    modifier = Modifier.fillMaxWidth().padding(16.dp))
            }
            is Loaded.Text -> Column(Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp)) {
                if (kind == CodeFiles.Preview.MARKDOWN) {
                    ChatMarkdown(s.text, labels.markdown)
                } else {
                    Text(s.text, style = BrainType.mono, color = c.t1,
                        modifier = Modifier.horizontalScroll(rememberScrollState()))
                }
                if (s.cut) {
                    Spacer(Modifier.height(8.dp))
                    Text(labels.textCut, style = BrainType.meta, color = c.t3)
                }
            }
        }
    }
}

/** The system back button / swipe while [enabled] (Android's `BackHandler`; iOS has none: the screens have their own «up» and «close»). */
@Composable
expect fun FileBrowserBackHandler(enabled: Boolean, onBack: () -> Unit)

/** A picture of the browsed folder decoded for display; null = it cannot be decoded. */
expect fun decodeFileImage(bytes: ByteArray): androidx.compose.ui.graphics.ImageBitmap?

/**
 * The leading glyph of a row: [glyph] is an emoji (📁 folder, 📄 file, 🔒 locked) or an arrow. Android draws it as text; iOS has no
 * colour-emoji font in the Compose renderer (it shows «?»), so it draws a vector icon for the three emoji.
 */
@Composable
expect fun FileEntryGlyph(glyph: String)
