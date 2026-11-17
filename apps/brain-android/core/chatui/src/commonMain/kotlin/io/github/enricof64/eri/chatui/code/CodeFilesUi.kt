package io.github.enricof64.eri.chatui.code

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.Image
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.InsertDriveFile
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.CodeFileEntry
import io.github.enricof64.eri.shared.history.CodeFiles
import io.github.enricof64.eri.ui.components.ChatMarkdown
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.decodeToImageBitmap
import org.jetbrains.compose.resources.stringResource

/**
 * The «Files» tab: the session's workspace, read-only (SPEC §147). Folders open, text, Markdown and images preview; locked, large and binary
 * files say why they are not shown. Nothing here writes or downloads.
 */
@Composable
internal fun FilesPane(controller: CodeController, o: OpenCode) {
    val c = BrainTheme.colors
    val f = o.files
    val preview = f.preview
    if (preview != null) { PreviewPane(controller, preview); return }
    val root = stringResource(Res.string.codeui_files_root)
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            if (f.path.isNotEmpty()) IconButton(onClick = controller::up) { Icon(Icons.Rounded.ArrowUpward, stringResource(Res.string.codeui_files_up), tint = c.t1) }
            Row(Modifier.weight(1f).horizontalScroll(rememberScrollState())) {
                CodeFiles.crumbs(f.path, root).forEachIndexed { i, (name, path) ->
                    if (i > 0) Text(" / ", style = BrainType.mono, color = c.t3)
                    Text(name, style = BrainType.mono, color = if (path == f.path) c.t1 else c.t2, modifier = Modifier.clickable { controller.browse(path) })
                }
            }
        }
        when {
            f.error -> Text(stringResource(Res.string.codeui_files_failed), style = BrainType.body, color = c.rose, modifier = Modifier.padding(Space.xl))
            f.loaded && f.entries.isEmpty() -> Text(stringResource(Res.string.codeui_files_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(Space.xl))
            else -> LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = Space.xl)) {
                items(f.entries, key = { it.path }) { e -> EntryRow(e) { controller.open(e) } }
                if (f.truncated) item("trunc") { Text(stringResource(Res.string.codeui_files_truncated), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(Space.md)) }
            }
        }
    }
}

@Composable
private fun EntryRow(e: CodeFileEntry, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = Space.md + 4.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Icon(if (e.isDir) Icons.Rounded.Folder else Icons.AutoMirrored.Rounded.InsertDriveFile, null, Modifier.size(20.dp), tint = if (e.isDir) c.amber else c.t2)
        Text(e.name, style = BrainType.body, color = if (e.ignored) c.t3 else c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        if (!e.isDir) Text(CodeFiles.size(e.size), style = BrainType.meta, color = c.t3)
    }
}

@Composable
private fun PreviewPane(controller: CodeController, p: FilePreview) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(p.entry.path, style = BrainType.mono, color = c.t1, maxLines = 1, overflow = TextOverflow.StartEllipsis, modifier = Modifier.weight(1f))
            IconButton(onClick = controller::closePreview) { Icon(Icons.Rounded.Close, stringResource(Res.string.codeui_preview_close), tint = c.t1) }
        }
        when (p) {
            is FilePreview.Loading -> Unit
            is FilePreview.Unavailable -> Text(
                stringResource(when (p.why) {
                    "locked" -> Res.string.codeui_preview_locked
                    "large" -> Res.string.codeui_preview_large
                    "binary" -> Res.string.codeui_preview_binary
                    else -> Res.string.codeui_preview_error
                }),
                style = BrainType.body, color = c.t2, modifier = Modifier.padding(Space.xl),
            )
            is FilePreview.Image -> {
                val bmp = remember(p.bytes) { runCatching { p.bytes.decodeToImageBitmap() }.getOrNull() }
                if (bmp != null) Image(bmp, p.entry.name, Modifier.fillMaxSize().padding(Space.md), contentScale = ContentScale.Fit)
                else Text(stringResource(Res.string.codeui_preview_error), style = BrainType.body, color = c.t2, modifier = Modifier.padding(Space.xl))
            }
            is FilePreview.Text -> Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(Space.md)) {
                if (p.markdown) ChatMarkdown(
                    p.text,
                    ChatMarkdownLabels(
                        copyCode = stringResource(Res.string.chat_copy_code), copied = stringResource(Res.string.chat_copied), code = stringResource(Res.string.chat_code),
                    ),
                )
                else Text(p.text, style = BrainType.mono, color = c.t1, modifier = Modifier.horizontalScroll(rememberScrollState()), softWrap = false)
            }
        }
    }
}
