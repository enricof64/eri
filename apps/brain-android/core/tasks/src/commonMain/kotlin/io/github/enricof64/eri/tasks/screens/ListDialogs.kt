// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.People
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch

/** The colours offered for a list (written as the calendar's colour: Nextcloud, Apple, Tasks.org show it too). */
private val listColors = listOf("#E53935", "#FB8C00", "#FDD835", "#43A047", "#00ACC1", "#1E88E5", "#8E24AA", "#D81B60", "#6D4C41", "#757575")

private fun hexColor(s: String?): Color? {
    val h = s?.trim()?.removePrefix("#") ?: return null
    if (h.length != 6 && h.length != 8) return null
    val v = h.take(6).toLongOrNull(16) ?: return null
    return Color(0xFF000000L or v)
}

private fun message(e: Exception): String = (e as? BrainApiException)?.message ?: e.message ?: "error"

@Composable
private fun ColorPicker(selected: String?, onPick: (String?) -> Unit) {
    Text(stringResource(Res.string.list_color), style = MaterialTheme.typography.labelLarge)
    LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        items(listColors) { hex ->
            val on = selected.equals(hex, ignoreCase = true)
            val desc = stringResource(Res.string.list_color_desc, hex)
            Box(
                Modifier.size(32.dp).clip(CircleShape).background(hexColor(hex) ?: Color.Gray)
                    .border(if (on) 3.dp else 0.dp, MaterialTheme.colorScheme.onSurface, CircleShape)
                    .clickable { onPick(if (on) null else hex) }
                    .semantics { contentDescription = desc },
                contentAlignment = Alignment.Center,
            ) { if (on) Icon(Icons.Rounded.Check, null, tint = Color.White, modifier = Modifier.size(18.dp)) }
        }
    }
}

/**
 * «+ Nuova lista» from the drawer: a name, a colour, and optionally the
 * people it is shared with (the same one-step household list as #157/#159:
 * somebody without Nextcloud yet gets it when they link it). [onDone] gets
 * the new list's id (to open it) or null when cancelled / not in my store.
 */
@Composable
fun NewListDialog(api: (suspend () -> TasksApi)?, onDone: (created: Boolean, listId: String?) -> Unit) {
    val scope = rememberCoroutineScope()
    var name by remember { mutableStateOf("") }
    var color by remember { mutableStateOf<String?>(null) }
    var sharing by remember { mutableStateOf(false) }
    var people by remember { mutableStateOf<People?>(null) }
    var chosen by remember { mutableStateOf(setOf<String>()) }
    var notify by remember { mutableStateOf(true) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(sharing) {
        if (sharing && people == null) {
            try { people = api?.invoke()?.people() } catch (e: Exception) { error = message(e) }
        }
    }
    AlertDialog(
        onDismissRequest = { if (!busy) onDone(false, null) },
        title = { Text(stringResource(Res.string.new_list)) },
        text = {
            Column(Modifier.heightIn(max = 520.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedTextField(value = name, onValueChange = { name = it.take(100) }, singleLine = true,
                    label = { Text(stringResource(Res.string.list_name)) })
                ColorPicker(color) { color = it }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(Res.string.list_share_with), Modifier.weight(1f))
                    Switch(checked = sharing, onCheckedChange = { sharing = it })
                }
                if (sharing) {
                    val p = people
                    if (p == null && error == null) CircularProgressIndicator(Modifier.size(24.dp))
                    if (p != null && p.people.isEmpty()) Text(stringResource(Res.string.share_nobody), style = MaterialTheme.typography.bodySmall)
                    p?.people?.forEach { person ->
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Checkbox(checked = person.userId in chosen, onCheckedChange = { on ->
                                chosen = if (on) chosen + person.userId else chosen - person.userId
                            })
                            Column(Modifier.weight(1f)) {
                                Text(person.displayName.ifBlank { person.userId })
                                if (!person.linked) Text(stringResource(Res.string.shared_list_pending_hint),
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        }
                    }
                    if (chosen.isNotEmpty()) Row(verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(checked = notify, onCheckedChange = { notify = it })
                        Text(stringResource(Res.string.list_notify), Modifier.weight(1f))
                    }
                }
                error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            }
        },
        confirmButton = {
            TextButton(enabled = !busy && name.isNotBlank(), onClick = {
                busy = true
                scope.launch {
                    try {
                        val a = api?.invoke() ?: throw BrainApiException(0, "network", "offline")
                        val members = if (sharing) chosen.toList() else emptyList()
                        val id = if (members.isEmpty()) a.createList(name.trim(), color).id
                        else a.createSharedList(name.trim(), members, null, notify, color).list?.id
                        onDone(true, id)
                    } catch (e: Exception) {
                        error = message(e)
                    } finally {
                        busy = false
                    }
                }
            }) { Text(stringResource(Res.string.create)) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = { onDone(false, null) }) { Text(stringResource(Res.string.cancel)) } },
    )
}

/** Name and colour of one of MY lists. */
@Composable
fun EditListDialog(api: (suspend () -> TasksApi)?, list: LocalList, onDone: (changed: Boolean) -> Unit) {
    val scope = rememberCoroutineScope()
    var name by remember(list.id) { mutableStateOf(list.name) }
    var color by remember(list.id) { mutableStateOf(list.color) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    AlertDialog(
        onDismissRequest = { if (!busy) onDone(false) },
        title = { Text(stringResource(Res.string.list_edit)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedTextField(value = name, onValueChange = { name = it.take(100) }, singleLine = true,
                    label = { Text(stringResource(Res.string.list_name)) })
                ColorPicker(color) { color = it }
                error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            }
        },
        confirmButton = {
            TextButton(enabled = !busy && name.isNotBlank(), onClick = {
                busy = true
                scope.launch {
                    try {
                        val a = api?.invoke() ?: throw BrainApiException(0, "network", "offline")
                        a.renameList(list.id, name.trim().takeIf { it != list.name },
                            color?.takeIf { !it.equals(list.color, ignoreCase = true) })
                        onDone(true)
                    } catch (e: Exception) {
                        error = message(e)
                    } finally {
                        busy = false
                    }
                }
            }) { Text(stringResource(Res.string.ok)) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = { onDone(false) }) { Text(stringResource(Res.string.cancel)) } },
    )
}

/**
 * Deleting a list, with its tasks. Only for MY lists: one shared with me is
 * explained instead (it would vanish for everybody; its owner decides).
 */
@Composable
fun DeleteListDialog(api: (suspend () -> TasksApi)?, list: LocalList, openTasks: Int, onDone: (deleted: Boolean) -> Unit) {
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    if (list.shared) {
        AlertDialog(
            onDismissRequest = { onDone(false) },
            title = { Text(stringResource(Res.string.list_delete_title, list.name)) },
            text = { Text(stringResource(Res.string.list_delete_not_owner, list.owner ?: stringResource(Res.string.list_owner_unknown))) },
            confirmButton = { TextButton(onClick = { onDone(false) }) { Text(stringResource(Res.string.ok)) } },
        )
        return
    }
    AlertDialog(
        onDismissRequest = { if (!busy) onDone(false) },
        title = { Text(stringResource(Res.string.list_delete_title, list.name)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                Text(stringResource(Res.string.list_delete_body, openTasks))
                if (list.sharedOut || list.isShared) Text(stringResource(Res.string.list_delete_shared),
                    color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            }
        },
        confirmButton = {
            TextButton(enabled = !busy, onClick = {
                busy = true
                scope.launch {
                    try {
                        val a = api?.invoke() ?: throw BrainApiException(0, "network", "offline")
                        a.deleteList(list.id)
                        onDone(true)
                    } catch (e: Exception) {
                        error = message(e)
                    } finally {
                        busy = false
                    }
                }
            }) { Text(stringResource(Res.string.delete), color = MaterialTheme.colorScheme.error) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = { onDone(false) }) { Text(stringResource(Res.string.cancel)) } },
    )
}
