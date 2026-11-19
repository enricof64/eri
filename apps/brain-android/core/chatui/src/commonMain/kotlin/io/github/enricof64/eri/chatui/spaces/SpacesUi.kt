package io.github.enricof64.eri.chatui.spaces

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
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
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.ChatController
import io.github.enricof64.eri.chatui.panel.PanelMarker
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.spaces_cancel
import io.github.enricof64.eri.chatui.resources.spaces_chat_private
import io.github.enricof64.eri.chatui.resources.spaces_create
import io.github.enricof64.eri.chatui.resources.spaces_filter_all
import io.github.enricof64.eri.chatui.resources.spaces_filter_personal
import io.github.enricof64.eri.chatui.resources.spaces_new_chat_in
import io.github.enricof64.eri.chatui.resources.spaces_new_project
import io.github.enricof64.eri.chatui.resources.spaces_new_project_in
import io.github.enricof64.eri.chatui.resources.spaces_new_work_chat
import io.github.enricof64.eri.chatui.resources.spaces_new_work_chat_sub
import io.github.enricof64.eri.chatui.resources.spaces_private_hint
import io.github.enricof64.eri.chatui.resources.spaces_private_label
import io.github.enricof64.eri.chatui.resources.spaces_project_name
import io.github.enricof64.eri.chatui.resources.spaces_projects_empty
import io.github.enricof64.eri.chatui.resources.spaces_projects_failed
import io.github.enricof64.eri.chatui.resources.spaces_projects_loading
import io.github.enricof64.eri.chatui.resources.spaces_retry
import io.github.enricof64.eri.chatui.resources.spaces_shared_hint
import io.github.enricof64.eri.chatui.resources.spaces_start
import io.github.enricof64.eri.chatui.resources.spaces_work_chip
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.spaces.SpaceProject
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/** The quiet «Work · Acme» marker of a chat row; nothing for a personal chat. */
@Composable
fun SpaceChatMarker(cv: HistoryConversation, controller: ChatController) {
    val model = controller.spaces ?: return
    val id = ChatSpaceRules.spaceOf(cv) ?: return
    val workSpaces by model.workSpaces.collectAsState()
    val name = cv.space?.name?.takeIf { it.isNotBlank() } ?: workSpaces.firstOrNull { it.id == id }?.name ?: return
    Row(Modifier.padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
        PanelMarker(stringResource(Res.string.spaces_work_chip, name))
        if (ChatSpaceRules.isPrivate(cv)) PrivateMark()
    }
}

/** The lock and «Private» of a work chat only its author sees. */
@Composable
fun PrivateMark() {
    val c = BrainTheme.colors
    Row(verticalAlignment = Alignment.CenterVertically) {
        Icon(Icons.Rounded.Lock, null, Modifier.size(12.dp), tint = c.t3)
        Text(stringResource(Res.string.spaces_private_label), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(start = 3.dp))
    }
}

/** «All spaces · Personal · Acme»: narrows the list that already holds every space; shown only when the person has a work space. */
@Composable
fun SpaceFilterRow(controller: ChatController) {
    val model = controller.spaces ?: return
    val spaces by model.workSpaces.collectAsState()
    if (spaces.isEmpty()) return
    val selected by model.selected.collectAsState()
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = Space.gutter, vertical = Space.xs), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        SpaceChip(stringResource(Res.string.spaces_filter_all), selected == null) { model.select(null) }
        SpaceChip(stringResource(Res.string.spaces_filter_personal), selected == ChatSpaceRules.PERSONAL) { model.select(ChatSpaceRules.PERSONAL) }
        spaces.forEach { s -> SpaceChip(s.name.ifBlank { s.id }, selected == s.id) { model.select(s.id) } }
    }
}

@Composable
private fun SpaceChip(label: String, selected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(50)
    Text(
        label, style = BrainType.bodySmall, color = if (selected) c.bg else c.t2, maxLines = 1,
        modifier = Modifier.clip(shape).background(if (selected) c.t1 else c.s2).border(BorderStroke(1.dp, c.line), shape)
            .semantics { role = Role.Tab; this.selected = selected }
            .clickable(onClick = onClick).padding(horizontal = 12.dp, vertical = 6.dp),
    )
}

/**
 * A new chat in a work project asks one thing: shared with the project (the default) or private to its author (SPEC §54.2).
 * [blocked] is the sentence for a server that cannot be reached: it replaces the choice, because the chat needs the server.
 */
@Composable
fun WorkChatVisibilityDialog(projectName: String, spaceName: String?, blocked: String?, onStart: (private: Boolean) -> Unit, onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    var private by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.spaces_new_chat_in, projectName)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (spaceName != null) Text(spaceName, style = BrainType.meta, color = c.t3)
                if (blocked != null) Text(blocked, style = BrainType.bodySmall, color = c.rose)
                else Row(
                    Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).clickable(role = Role.Switch) { private = !private }.padding(vertical = 2.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(Res.string.spaces_chat_private), style = BrainType.body, color = c.t1)
                        Text(stringResource(if (private) Res.string.spaces_private_hint else Res.string.spaces_shared_hint), style = BrainType.meta, color = c.t3)
                    }
                    BrainSwitch(private, { private = it })
                }
            }
        },
        confirmButton = { TextButton(enabled = blocked == null, onClick = { onStart(private) }) { Text(stringResource(Res.string.spaces_start)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.spaces_cancel)) } },
    )
}

/** A new project of a work space: a name, nothing of the personal «Belongs to» (SPEC §78.2). [onCreate] returns the reason it failed, or null. */
@Composable
fun NewWorkProjectDialog(spaceName: String, onCreate: suspend (name: String) -> String?, onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    var name by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = { Text(stringResource(Res.string.spaces_new_project_in, spaceName)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(name, { name = it; error = null }, singleLine = true, label = { Text(stringResource(Res.string.spaces_project_name)) }, modifier = Modifier.fillMaxWidth())
                error?.let { Text(it, style = BrainType.bodySmall, color = c.rose) }
            }
        },
        confirmButton = {
            TextButton(enabled = name.isNotBlank() && !busy, onClick = {
                busy = true
                scope.launch { val e = onCreate(name.trim()); busy = false; if (e == null) onDismiss() else error = e }
            }) { Text(stringResource(Res.string.spaces_create)) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onDismiss) { Text(stringResource(Res.string.spaces_cancel)) } },
    )
}

private sealed interface ProjectsLoad {
    data object Loading : ProjectsLoad
    data object Failed : ProjectsLoad
    data class Ok(val projects: List<SpaceProject>) : ProjectsLoad
}

/**
 * «New work chat» (SPEC §404.2): the person's work space (a chip each when there are several), its projects, and «New project».
 * A project starts the shared / private question; once answered the empty chat opens in that project's space.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun NewWorkChatSheet(controller: ChatController, onDismiss: () -> Unit, startAt: StartDialog? = null) {
    val model = controller.spaces ?: return
    val c = BrainTheme.colors
    val workSpaces by model.workSpaces.collectAsState()
    var spaceId by remember { mutableStateOf(workSpaces.firstOrNull()?.id) }
    var attempt by remember { mutableStateOf(0) }
    var load by remember { mutableStateOf<ProjectsLoad>(ProjectsLoad.Loading) }
    var chosen by remember { mutableStateOf<SpaceProject?>(null) }
    var creating by remember { mutableStateOf(startAt == StartDialog.PROJECT) }
    var startError by remember { mutableStateOf<String?>(null) }
    val blocked = remember { controller.workChatBlocked() }
    val scope = rememberCoroutineScope()
    val space = workSpaces.firstOrNull { it.id == spaceId }
    LaunchedEffect(spaceId, attempt) {
        val id = spaceId ?: return@LaunchedEffect
        if (blocked != null) return@LaunchedEffect
        load = ProjectsLoad.Loading
        load = try { ProjectsLoad.Ok(model.backend.projects(id)) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (_: Exception) { ProjectsLoad.Failed }
    }
    LaunchedEffect(startAt, load) { if (startAt == StartDialog.CHAT && chosen == null) (load as? ProjectsLoad.Ok)?.projects?.firstOrNull()?.let { chosen = it } }
    ModalBottomSheet(onDismissRequest = onDismiss, containerColor = c.s1) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(Res.string.spaces_new_work_chat), style = BrainType.cardTitle, color = c.t1)
            Text(stringResource(Res.string.spaces_new_work_chat_sub), style = BrainType.meta, color = c.t3)
            if (workSpaces.size > 1) Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                workSpaces.forEach { s -> SpaceChip(s.name.ifBlank { s.id }, s.id == spaceId) { spaceId = s.id } }
            }
            when {
                blocked != null -> Text(blocked, style = BrainType.bodySmall, color = c.rose)
                load is ProjectsLoad.Loading -> Text(stringResource(Res.string.spaces_projects_loading), style = BrainType.bodySmall, color = c.t3)
                load is ProjectsLoad.Failed -> {
                    Text(stringResource(Res.string.spaces_projects_failed), style = BrainType.bodySmall, color = c.rose)
                    TextButton(onClick = { attempt++ }) { Text(stringResource(Res.string.spaces_retry), color = c.t1) }
                }
                else -> {
                    val projects = (load as ProjectsLoad.Ok).projects
                    if (projects.isEmpty()) Text(stringResource(Res.string.spaces_projects_empty), style = BrainType.bodySmall, color = c.t3)
                    else LazyColumn(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        items(projects, key = { it.id }) { p ->
                            Text(p.name.ifBlank { p.id }, style = BrainType.body, color = c.t1, maxLines = 1,
                                modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).clickable(role = Role.Button) { chosen = p }.padding(horizontal = 4.dp, vertical = 12.dp))
                        }
                    }
                }
            }
            startError?.let { Text(it, style = BrainType.bodySmall, color = c.rose) }
            if (blocked == null && space != null) BrainButton(stringResource(Res.string.spaces_new_project), onClick = { creating = true }, icon = Icons.Rounded.Add, height = 40.dp)
            Spacer(Modifier.size(Space.lg))
        }
    }
    val picked = chosen
    if (picked != null && space != null) WorkChatVisibilityDialog(
        projectName = picked.name.ifBlank { picked.id }, spaceName = space.name.takeIf { workSpaces.size > 1 }, blocked = null,
        onStart = { private ->
            chosen = null
            scope.launch {
                val e = controller.startWorkChat(space.id, picked, private)
                if (e == null) onDismiss() else startError = e
            }
        },
        onDismiss = { chosen = null },
    )
    if (creating && space != null) NewWorkProjectDialog(
        spaceName = space.name.ifBlank { space.id },
        onCreate = { name ->
            val (created, err) = controller.createWorkProject(space.id, name)
            if (created != null) { attempt++; chosen = created }
            err
        },
        onDismiss = { creating = false },
    )
}

/** What the debug launch argument `-eriDevWorkDialog` opens at start. */
enum class StartDialog { CHAT, PROJECT }

/** The «New work chat» entry of the Projects page; drawn only for a person who has a work space. */
@Composable
fun NewWorkChatButton(controller: ChatController, modifier: Modifier = Modifier, startAt: StartDialog? = null) {
    val model = controller.spaces ?: return
    val spaces by model.workSpaces.collectAsState()
    if (spaces.isEmpty()) return
    var open by remember { mutableStateOf(false) }
    LaunchedEffect(startAt) { if (startAt != null) open = true }
    BrainButton(stringResource(Res.string.spaces_new_work_chat), onClick = { open = true }, icon = Icons.Rounded.Add, height = 40.dp, modifier = modifier)
    if (open) NewWorkChatSheet(controller, onDismiss = { open = false }, startAt = startAt)
}
