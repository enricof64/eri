// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.Destination
import io.github.enricof64.eri.files.FavouriteFolder
import io.github.enricof64.eri.files.FolderLink
import io.github.enricof64.eri.files.FolderPicker
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.filesui.resources.*
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/**
 * One link inside a project folder (SPEC 1012): a folder that lives elsewhere. It opens the REAL folder; an unavailable one is greyed and
 * says only "Not available" (the server never tells why). [onRemove] is null for a person who may not change the project folder.
 */
@Composable
internal fun LinkRow(l: FolderLink, onOpen: () -> Unit, onRemove: (() -> Unit)?) {
    val ok = l.available
    Row(
        Modifier.fillMaxWidth().heightIn(min = 56.dp).clickable(enabled = ok, onClick = onOpen).padding(start = 16.dp, end = 4.dp, top = 4.dp, bottom = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Rounded.Link, null, tint = if (ok) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
        Column(Modifier.weight(1f).padding(horizontal = 12.dp)) {
            Text(l.label, style = MaterialTheme.typography.bodyLarge, maxLines = 2, overflow = TextOverflow.Ellipsis,
                color = if (ok) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant)
            val sub = if (ok) l.target?.let { t -> (t.parentName ?: t.space) + " › " + t.name }.orEmpty() else stringResource(Res.string.link_unavailable)
            if (sub.isNotEmpty()) Text(sub, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        if (onRemove != null) IconButton(onRemove) { Icon(Icons.Rounded.Close, stringResource(Res.string.link_remove)) }
    }
}

/** The favourites of the person at the top of the list of spaces: shortcuts, not copies. Nothing is shown without the capability or without any. */
@Composable
internal fun FavouritesBar(env: FilesEnv, capsRev: Int, open: (FavouriteFolder) -> Unit) {
    val on = remember(env, capsRev) { Capability.FOLDER_LINKS in env.backend.capabilities }
    var reload by remember { mutableStateOf(0) }
    var list by remember { mutableStateOf<List<FavouriteFolder>>(emptyList()) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(env, on, reload) { if (on) list = env.repo.favourites().orEmpty() }
    if (!on || list.isEmpty()) return
    Column(Modifier.fillMaxWidth()) {
        Text(stringResource(Res.string.favourites_title), Modifier.padding(start = 16.dp, top = 8.dp), style = MaterialTheme.typography.titleSmall)
        for (f in list) Row(
            Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(enabled = f.available) { open(f) }.padding(start = 16.dp, end = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Rounded.Star, null, tint = if (f.available) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
            Column(Modifier.weight(1f).padding(horizontal = 12.dp)) {
                Text(f.label, maxLines = 1, overflow = TextOverflow.Ellipsis, color = if (f.available) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant)
                if (!f.available) Text(stringResource(Res.string.link_unavailable), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            IconButton({ scope.launch { runCatching { env.repo.removeFavourite(f.id) }; reload++ } }) { Icon(Icons.Rounded.Close, stringResource(Res.string.favourite_remove)) }
        }
    }
}

/** "Link a folder": a full-screen picker over every space the person can read (never a Projects space). Nothing is moved or copied. */
@Composable
internal fun LinkFolderDialog(env: FilesEnv, spaces: List<Space>, onDismiss: () -> Unit, onChosen: (Destination, Boolean) -> Unit) {
    val picker = remember(env) { FolderPicker(env.repo, spaces, forLink = true, now = env.nowMs) }
    Dialog(onDismiss, FullScreen) {
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.screenInsets()) {
                Text(stringResource(Res.string.link_picker_title), style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(start = 16.dp, top = 16.dp, end = 16.dp))
                FolderPickerContent(picker, stringResource(Res.string.link_here), onDismiss, { d, _ ->
                    // a folder shared with the person, not theirs, is linked only after they confirm
                    onChosen(d, spaces.firstOrNull { it.name == d.space }?.manage == false)
                }, note = stringResource(Res.string.link_note))
            }
        }
    }
}
