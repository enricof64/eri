// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.Member
import io.github.enricof64.eri.tasks.data.People
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch

/** A stable colour per person (same in every list and on every phone), read from the theme so it stays legible in light mode. */
@Composable
fun avatarColor(key: String?): Color {
    val c = BrainTheme.colors
    val palette = listOf(c.aqua, c.lilac, c.amber, c.rose)
    return palette[(key ?: "?").hashCode().mod(palette.size)]
}

/** One person's initials in a small circle (dashed look = pending: not linked yet). */
@Composable
fun Avatar(m: Member, size: Int = 20) {
    val c = avatarColor(m.userId ?: m.displayName)
    Box(
        Modifier.size(size.dp).clip(CircleShape)
            .background(if (m.pending) Color.Transparent else c.copy(alpha = 0.35f))
            .border(1.dp, c, CircleShape),
        contentAlignment = Alignment.Center,
    ) {
        Text(m.initials.ifBlank { m.displayName.take(1).uppercase() }, fontSize = (size * 0.45f).sp,
            color = MaterialTheme.colorScheme.onSurface, maxLines = 1)
    }
}

/** The members of a shared list as initials (max 4, then «+n»). */
@Composable
fun MemberAvatars(members: List<Member>, me: String?, size: Int = 20) {
    val names = members.joinToString(", ") { it.displayName }
    val desc = stringResource(Res.string.members_desc, names)
    Row(horizontalArrangement = Arrangement.spacedBy(2.dp), modifier = Modifier.semantics { contentDescription = desc }) {
        members.sortedBy { it.userId == me }.take(4).forEach { Avatar(it, size) }
        if (members.size > 4) Text(" +${members.size - 4}", style = MaterialTheme.typography.labelSmall)
    }
}

/** «aggiunta da Bob» / «completata da te» for a task of a shared list; null otherwise. */
@Composable
fun attributionLine(t: LocalTask, list: LocalList?, me: String?): String? {
    if (list == null || !list.isShared) return null
    val f = t.fields
    fun who(u: String) = if (u == me) null else list.nameOf(u) ?: u
    return when {
        f.done && f.completedBy != null -> who(f.completedBy!!)?.let { stringResource(Res.string.completed_by, it) }
            ?: stringResource(Res.string.completed_by_you)
        // made in another app by somebody the server could not tell (§36.9.1): never a guessed person
        f.done && f.completedExt -> stringResource(Res.string.completed_by_other_app)
        f.createdBy != null && f.createdBy != me -> stringResource(Res.string.created_by, who(f.createdBy!!) ?: f.createdBy!!)
        f.createdBy == null && f.createdExt -> stringResource(Res.string.created_by_other_app)
        else -> null
    }
}

/** «→ Bob» / «→ te» chip text for an assigned task. */
@Composable
fun assigneeLabel(t: LocalTask, list: LocalList?, me: String?): String? {
    val a = t.fields.assignedTo ?: return null
    return "→ " + if (a == me) stringResource(Res.string.assigned_you) else (list?.nameOf(a) ?: a)
}

/** The assignee menu of the editor: nobody, or an active member of the shared list. */
@Composable
fun AssigneePicker(list: LocalList, me: String?, current: String?, enabled: Boolean, onPick: (String?) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(stringResource(Res.string.assigned_to) + ": ", style = MaterialTheme.typography.labelLarge)
        TextButton(onClick = { open = true }, enabled = enabled) {
            Text(current?.let { if (it == me) stringResource(Res.string.assigned_you) else list.nameOf(it) ?: it }
                ?: stringResource(Res.string.assigned_nobody))
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            DropdownMenuItem(text = { Text(stringResource(Res.string.assigned_nobody)) }, onClick = { open = false; onPick(null) })
            list.members.filter { it.userId != null && !it.pending }.forEach { m ->
                DropdownMenuItem(
                    leadingIcon = { Avatar(m) },
                    text = { Text(if (m.userId == me) stringResource(Res.string.assigned_you) else m.displayName) },
                    onClick = { open = false; onPick(m.userId) },
                )
            }
        }
    }
}

/**
 * «Crea lista condivisa» (§36.9): a name, the people, optionally (admins)
 * who owns it, and my notifications. A person without Nextcloud yet is
 * marked: the list reaches them when they link it.
 */
@Composable
fun CreateSharedListDialog(api: (suspend () -> TasksApi)?, onDone: (created: Boolean) -> Unit) {
    val scope = rememberCoroutineScope()
    var people by remember { mutableStateOf<People?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var name by remember { mutableStateOf("") }
    var chosen by remember { mutableStateOf(setOf<String>()) }
    var owner by remember { mutableStateOf<String?>(null) }
    var ownerMenu by remember { mutableStateOf(false) }
    var notify by remember { mutableStateOf(true) }
    var busy by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) {
        try { people = api?.invoke()?.people() } catch (e: Exception) { error = (e as? BrainApiException)?.message ?: e.message }
    }
    AlertDialog(
        onDismissRequest = { onDone(false) },
        title = { Text(stringResource(Res.string.shared_list_new)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedTextField(value = name, onValueChange = { name = it }, singleLine = true,
                    label = { Text(stringResource(Res.string.list_name)) }, placeholder = { Text(stringResource(Res.string.shared_list_hint)) })
                error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                val p = people
                if (p == null && error == null) CircularProgressIndicator(Modifier.size(24.dp))
                if (p != null) {
                    if (p.people.isEmpty()) Text(stringResource(Res.string.share_nobody))
                    Text(stringResource(Res.string.shared_list_with), style = MaterialTheme.typography.labelLarge)
                    p.people.forEach { person ->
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
                    if (p.me.isAdmin) Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(stringResource(Res.string.shared_list_owner) + ": ", style = MaterialTheme.typography.labelLarge)
                        TextButton(onClick = { ownerMenu = true }) {
                            Text(owner?.let { o -> p.people.firstOrNull { it.userId == o }?.displayName } ?: stringResource(Res.string.assigned_you))
                        }
                        DropdownMenu(expanded = ownerMenu, onDismissRequest = { ownerMenu = false }) {
                            DropdownMenuItem(text = { Text(stringResource(Res.string.assigned_you)) }, onClick = { ownerMenu = false; owner = null })
                            p.people.filter { it.linked }.forEach { o ->
                                DropdownMenuItem(text = { Text(o.displayName) }, onClick = {
                                    ownerMenu = false; owner = o.userId; chosen = chosen - o.userId + p.me.userId
                                })
                            }
                        }
                    }
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(checked = notify, onCheckedChange = { notify = it })
                        Text(stringResource(Res.string.list_notify), Modifier.weight(1f))
                    }
                }
            }
        },
        confirmButton = {
            TextButton(enabled = !busy && name.isNotBlank() && chosen.isNotEmpty(), onClick = {
                busy = true
                scope.launch {
                    try {
                        (api?.invoke() ?: throw BrainApiException(0, "network", "offline")).createSharedList(name.trim(), chosen.toList(), owner, notify)
                        onDone(true)
                    } catch (e: Exception) {
                        error = (e as? BrainApiException)?.message ?: e.message
                    } finally {
                        busy = false
                    }
                }
            }) { Text(stringResource(Res.string.create)) }
        },
        dismissButton = { TextButton(onClick = { onDone(false) }) { Text(stringResource(Res.string.cancel)) } },
    )
}
