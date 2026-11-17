package io.github.enricof64.eri.chatui.composer

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.collectAsState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_cancel
import io.github.enricof64.eri.chatui.resources.chat_folder_chosen
import io.github.enricof64.eri.chatui.resources.chat_folder_choose
import io.github.enricof64.eri.chatui.resources.chat_folder_choose_this
import io.github.enricof64.eri.chatui.resources.chat_folder_done
import io.github.enricof64.eri.chatui.resources.chat_folder_link
import io.github.enricof64.eri.chatui.resources.chat_folder_local
import io.github.enricof64.eri.chatui.resources.chat_folder_local_setup
import io.github.enricof64.eri.chatui.resources.chat_folder_nc
import io.github.enricof64.eri.chatui.resources.chat_folder_nc_setup
import io.github.enricof64.eri.chatui.resources.chat_folder_nc_off
import io.github.enricof64.eri.chatui.resources.chat_folder_no_match
import io.github.enricof64.eri.chatui.resources.chat_folder_no_sub
import io.github.enricof64.eri.chatui.resources.chat_folder_off
import io.github.enricof64.eri.chatui.resources.chat_folder_remove
import io.github.enricof64.eri.chatui.resources.chat_folder_root
import io.github.enricof64.eri.chatui.resources.chat_folder_search
import io.github.enricof64.eri.chatui.resources.chat_folder_selected
import io.github.enricof64.eri.chatui.resources.chat_folder_title
import io.github.enricof64.eri.chatui.resources.chat_folder_up
import io.github.enricof64.eri.shared.history.FolderPicker
import io.github.enricof64.eri.shared.history.FolderPickerState
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

@Composable
private fun providerLabel(provider: String) = stringResource(if (provider == KnowledgeFolder.PROVIDER_LOCAL) Res.string.chat_folder_local else Res.string.chat_folder_nc)

/** The folders this chat works with, as chips above the field: tap the X to unlink. */
@Composable
fun LinkedFolderChips(folders: List<KnowledgeFolder>, onRemove: (KnowledgeFolder) -> Unit) {
    if (folders.isEmpty()) return
    val c = BrainTheme.colors
    val remove = stringResource(Res.string.chat_folder_remove)
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = Space.md, vertical = Space.xs),
        horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically,
    ) {
        folders.forEach { f ->
            Row(
                Modifier.height(36.dp).clip(RoundedCornerShape(18.dp)).background(c.s2).border(BorderStroke(1.dp, c.line), RoundedCornerShape(18.dp)).padding(start = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Rounded.Folder, null, Modifier.size(16.dp), tint = c.t2)
                Text(f.name, style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.widthIn(max = 160.dp).padding(horizontal = 6.dp))
                Box(Modifier.size(36.dp).clickable { onRemove(f) }.semantics { contentDescription = remove }, contentAlignment = Alignment.Center) {
                    Icon(Icons.Rounded.Close, null, Modifier.size(14.dp), tint = c.t3)
                }
            }
        }
    }
}

/** The picker as a full-screen sheet: sources, search, breadcrumb, sub-folders with «Choose», the chosen ones, «Done». */
@Composable
fun FolderPickerSheet(link: FolderLink) {
    val s by link.state.collectAsState()
    val st = s ?: return
    Dialog(onDismissRequest = link::close, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        val c = BrainTheme.colors
        Surface(Modifier.fillMaxSize(), color = c.bg) {
            Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).padding(horizontal = Space.md)) {
                Row(Modifier.fillMaxWidth().padding(vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(Res.string.chat_cancel), style = BrainType.body, color = c.t2, modifier = Modifier.clickable(onClick = link::close).padding(8.dp))
                    Text(stringResource(Res.string.chat_folder_title), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f).padding(horizontal = 8.dp), maxLines = 1)
                    Text(stringResource(Res.string.chat_folder_done), style = BrainType.body, color = c.t1, modifier = Modifier.clickable(onClick = link::done).padding(8.dp))
                }
                PickerBody(st, link)
            }
        }
    }
}

@Composable
private fun PickerBody(s: FolderPickerState, link: FolderLink) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
        // every source, also a Nextcloud that is not connected: the person sees what exists
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            s.tabs.forEach { (pv, ok) ->
                val on = pv == s.provider
                Row(
                    Modifier.height(34.dp).clip(CircleShape).background(if (on) c.t1 else c.s2).border(BorderStroke(1.dp, c.line), CircleShape)
                        .clickable { link.provider(pv) }.padding(horizontal = 12.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    if (!ok) Icon(Icons.Rounded.CloudOff, null, Modifier.size(14.dp), tint = if (on) c.bg else c.t3)
                    Text(providerLabel(pv) + if (ok) "" else " · " + stringResource(Res.string.chat_folder_off), style = BrainType.label, color = if (on) c.bg else c.t1, maxLines = 1)
                }
            }
        }
        if (s.configured == false && !s.loading) {
            Text(stringResource(if (s.provider == KnowledgeFolder.PROVIDER_LOCAL) Res.string.chat_folder_local else Res.string.chat_folder_nc_off), style = BrainType.cardTitle, color = c.t1)
            Text(stringResource(if (s.provider == KnowledgeFolder.PROVIDER_LOCAL) Res.string.chat_folder_local_setup else Res.string.chat_folder_nc_setup), style = BrainType.bodySmall, color = c.t3)
            return@Column
        }
        Row(
            Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(c.s2).border(BorderStroke(1.dp, c.line), RoundedCornerShape(14.dp)).padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Icon(Icons.Rounded.Search, null, Modifier.size(18.dp), tint = c.t3)
            Box(Modifier.weight(1f)) {
                if (s.query.isEmpty()) Text(stringResource(Res.string.chat_folder_search), style = BrainType.body, color = c.t3)
                BasicTextField(s.query, link::search, singleLine = true, textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth().testTag("folder-search"))
            }
        }
        if (!s.searching) {
            Row(Modifier.horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically) {
                val up = stringResource(Res.string.chat_folder_up)
                if (s.parent != null) Box(Modifier.size(36.dp).clickable(onClick = link::up).semantics { contentDescription = up }, contentAlignment = Alignment.Center) {
                    Icon(Icons.AutoMirrored.Rounded.ArrowBack, null, Modifier.size(18.dp), tint = c.t2)
                }
                FolderPicker.breadcrumbs(s.path).forEachIndexed { i, (name, path) ->
                    if (i > 0) Text("›", color = c.t3, modifier = Modifier.padding(horizontal = 2.dp))
                    Text(if (path == "/") stringResource(Res.string.chat_folder_root) else name, style = BrainType.label, color = c.t1, maxLines = 1,
                        modifier = Modifier.clickable { link.browse(path) }.padding(horizontal = 6.dp, vertical = 8.dp))
                }
            }
        }
        LazyColumn(Modifier.weight(1f)) {
            when {
                s.loading -> item("load") { Box(Modifier.fillMaxWidth().padding(Space.lg), contentAlignment = Alignment.Center) { CircularProgressIndicator(Modifier.size(28.dp), color = c.t2, strokeWidth = 2.dp) } }
                s.error != null -> item("err") { Text(s.error.orEmpty(), style = BrainType.bodySmall, color = c.rose, modifier = Modifier.padding(Space.sm)) }
                s.folders.isEmpty() -> item("empty") { Text(stringResource(if (s.searching) Res.string.chat_folder_no_match else Res.string.chat_folder_no_sub), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(Space.sm)) }
                else -> items(s.folders, key = { it.path }) { f ->
                    Row(Modifier.fillMaxWidth().clickable { link.browse(f.path) }.padding(vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.Folder, null, Modifier.size(22.dp), tint = c.t2)
                        Spacer(Modifier.size(10.dp))
                        Column(Modifier.weight(1f)) {
                            Text(f.name, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            if (s.searching) Text(f.path, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                        if (s.isSelected(f.path)) Icon(Icons.Rounded.CheckCircle, stringResource(Res.string.chat_folder_chosen), Modifier.size(20.dp), tint = c.t1)
                        else if (!s.full) Text(stringResource(Res.string.chat_folder_choose), style = BrainType.label, color = c.t1,
                            modifier = Modifier.clip(CircleShape).background(c.s2).clickable { link.choose(f.path) }.padding(horizontal = 14.dp, vertical = 8.dp))
                    }
                }
            }
        }
        if (!s.searching && s.path != "/") {
            val chosen = s.isSelected(s.path)
            Text(
                stringResource(if (chosen) Res.string.chat_folder_chosen else Res.string.chat_folder_choose_this), style = BrainType.label, color = if (chosen || s.full) c.t3 else c.bg,
                modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(if (chosen || s.full) c.s3 else c.t1)
                    .clickable(enabled = !chosen && !s.full) { link.choose(null) }.padding(vertical = 12.dp),
                textAlign = androidx.compose.ui.text.style.TextAlign.Center,
            )
        }
        if (s.selected.isNotEmpty()) {
            HorizontalDivider(color = c.line)
            Text(stringResource(Res.string.chat_folder_selected, s.selected.size, FolderPicker.MAX), style = BrainType.label, color = c.t2)
            val remove = stringResource(Res.string.chat_folder_remove)
            Column(Modifier.padding(bottom = Space.sm)) {
                s.selected.forEach { f ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(providerLabel(f.provider) + " · " + f.path, style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Box(Modifier.size(36.dp).clickable { link.remove(f) }.semantics { contentDescription = remove }, contentAlignment = Alignment.Center) {
                            Icon(Icons.Rounded.Close, null, Modifier.size(16.dp), tint = c.t3)
                        }
                    }
                }
            }
        }
    }
}
