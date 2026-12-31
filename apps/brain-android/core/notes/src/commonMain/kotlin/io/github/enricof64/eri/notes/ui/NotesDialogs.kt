// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.ui

import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.notes.resources.*
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.theme.BrainFonts
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/** «A / B/ » becomes «A/B»: no empty, «.» or «..» segments (the server refuses them). */
fun cleanFolderPath(name: String): String =
    name.split('/').map { it.trim() }.filter { it.isNotEmpty() && it != "." && it != ".." }.joinToString("/")

/** Move to / create a folder: a name (sub-folders with /) and the folders already there as chips. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun NoteFolderDialog(
    title: String,
    initial: String,
    folders: List<String>,
    confirm: String,
    onDismiss: () -> Unit,
    onSave: (String) -> Unit,
) {
    val c = BrainTheme.colors
    var value by remember { mutableStateOf(initial) }
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = c.s1,
        title = { Text(title, style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s19), color = c.t1) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedTextField(value = value, onValueChange = { value = it }, singleLine = true,
                    label = { Text(stringResource(Res.string.folder_name)) }, modifier = Modifier.fillMaxWidth())
                Text(stringResource(Res.string.folder_help), style = BrainType.meta, color = c.t3)
                if (folders.isNotEmpty()) {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        for (f in folders.take(12)) BrainChip(f, selected = value == f, onClick = { value = f }, icon = Icons.Outlined.Folder)
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = { onSave(value) }) { Text(confirm, color = c.t1, fontFamily = BrainFonts.Geist, fontWeight = FontWeight.SemiBold) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel), color = c.t2) } },
    )
}

/** «New folder»: a name, then [onCreate] gets the cleaned path (nothing happens for an empty one). */
@Composable
fun NewFolderDialog(onDismiss: () -> Unit, onCreate: (String) -> Unit) {
    NoteFolderDialog(
        title = stringResource(Res.string.new_folder),
        initial = "",
        folders = emptyList(),
        confirm = stringResource(Res.string.new_folder_create),
        onDismiss = onDismiss,
        onSave = { name ->
            onDismiss()
            val path = cleanFolderPath(name)
            if (path.isNotEmpty()) onCreate(path)
        },
    )
}

/** «Move to folder»: [current] preset, the [folders] already there as chips; [onSave] gets the typed name as it is. */
@Composable
fun MoveFolderDialog(current: String?, folders: List<String>, onDismiss: () -> Unit, onSave: (String) -> Unit) {
    NoteFolderDialog(
        title = stringResource(Res.string.move_folder),
        initial = current.orEmpty(),
        folders = folders,
        confirm = stringResource(Res.string.save),
        onDismiss = onDismiss,
        onSave = { onDismiss(); onSave(it) },
    )
}
