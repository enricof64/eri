// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import kotlinx.coroutines.launch
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceProject
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.components.SpaceOption
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * What ERI Chat knows of the person's spaces (SPEC §56, §78). ERI Chat has no
 * switcher: «Recenti» and «Progetti» show every space at once, and the space
 * of a request is the open chat's. [active] is that space (null = personal):
 * opening a chat of another space moves there silently ([openIn]).
 */
class ChatSpaces(
    val snapshot: SpaceSnapshot,
    /** The space of the open chat; null = personal. */
    val active: Space?,
    val personalName: String,
    val onSelect: suspend (spaceId: String?) -> Unit,
    /** The projects of a space the person can reach (`GET /v1/app/spaces/{id}/projects`). */
    val projects: suspend (spaceId: String) -> List<SpaceProject>,
    /**
     * Starts a work chat in [project] of the ACTIVE space (its chat folder is
     * created when it has none) and returns the new conversation's id; [private] = its author only.
     */
    val startWorkChat: suspend (project: SpaceProject, private: Boolean) -> String = { _, _ -> error("not offered") },
    /** The project of the last work chat started on this phone, pre-selected. */
    val lastProject: () -> String? = { null },
    /** SPEC §78: open [conversationId] (null = a new personal chat) in its space, moving there first. */
    val openIn: (spaceId: String?, conversationId: String?) -> Unit = { _, _ -> },
    /** SPEC §78: a new chat in the work project [brainProjectId] of [spaceId] (shared or private). */
    val startIn: (spaceId: String, brainProjectId: String, private: Boolean) -> Unit = { _, _, _ -> },
    /** SPEC §78: show the chat folder [folderId] of [spaceId] (Progetti), moving there first. */
    val openProjectIn: (spaceId: String?, folderId: String) -> Unit = { _, _ -> },
    /** #30: ERI Code's new session on the work project [projectId] of [spaceId], moving there first. */
    val startCodeIn: (spaceId: String, projectId: String) -> Unit = { _, _ -> },
    /** A new project of a work space (`POST /v1/app/spaces/{id}/projects`): never a personal/family folder. */
    val createWorkProject: suspend (spaceId: String, name: String) -> SpaceProject = { _, _ -> error("not offered") },
    /** A chat folder asked from «Progetti» before a move to its space: shown once the move is done. */
    val pendingFolder: String? = null,
    val onPendingFolderHandled: () -> Unit = {},
    /** A draft for the composer of a chat just started from another app (conversation id → text). */
    val pendingDraft: Pair<String, String>? = null,
    val onPendingDraftHandled: () -> Unit = {},
    /** Whether a work space has members other than the person (null = unknown): decides if a move into it is confirmed. */
    val otherMembers: suspend (spaceId: String) -> Boolean? = { null },
) {
    enum class NewChatRoute { HERE, WORK_PROJECT, PERSONAL }

    companion object {
        /** #30: «no project» in «A quale progetto?»: a normal chat. */
        const val NO_PROJECT = ""
        /** #30: space names are shown only when the person's projects live in two or more work spaces. */
        fun labelsShown(projectSpaceIds: Collection<String?>): Boolean =
            projectSpaceIds.filter(SpaceRules::isWorkId).toSet().size > 1
        /** #30: the dialog's first choice: the open chat's project when it is one of [projects], else no project. */
        fun initialChoice(projects: List<SpaceProject>, current: String?): String =
            current?.takeIf { id -> projects.any { it.id == id } } ?: NO_PROJECT
        /** #30: the private switch's subtitle says the CURRENT state. */
        fun visibilityHint(private: Boolean): org.jetbrains.compose.resources.StringResource =
            if (private) Res.string.space_chat_private_hint else Res.string.space_chat_shared_hint

        /** Where a new chat goes (SPEC §78, ticket: the person is always the person): a work project's chat in its space; anything else is personal, never the space of the chat opened last. */
        fun newChatRoute(activeSpace: String?, folderSpace: String?, folderIsWorkProject: Boolean, hasFolder: Boolean): NewChatRoute =
            when {
                hasFolder && folderSpace != null && folderIsWorkProject -> NewChatRoute.WORK_PROJECT
                activeSpace != null -> NewChatRoute.PERSONAL
                else -> NewChatRoute.HERE
            }
    }

    /** SPEC §78: ERI Chat never shows the switcher (the Second Brain app keeps it). */
    val visible: Boolean get() = false

    /** The person's work spaces (spaces on); empty = ERI Chat is exactly as before. */
    val workSpaces: List<Space> get() = if (snapshot.enabled) snapshot.spaces.filter { it.isWork } else emptyList()

    val hasWork: Boolean get() = workSpaces.isNotEmpty()

    /** Whether something of [spaceId] (null / `personal:` = personal) lives outside the open chat's space. */
    fun differs(spaceId: String?): Boolean = spaceId?.takeIf(SpaceRules::isWorkId) != active?.id

    fun nameOf(spaceId: String?): String =
        spaceId?.takeIf(SpaceRules::isWorkId)?.let { id -> snapshot.spaces.firstOrNull { it.id == id }?.name } ?: personalName

    fun option(spaceId: String?): SpaceOption? = spaceId?.takeIf(SpaceRules::isWorkId)?.let { id ->
        snapshot.spaces.firstOrNull { it.id == id }?.let { SpaceOption(it.id, it.name, true, it.color) }
    }

    val options: List<SpaceOption>
        get() = snapshot.spaces.map { SpaceOption(it.id, if (it.isWork) it.name else personalName, it.isWork, it.color) }

    /** The active space as the composer / top bar shows it; null = personal. */
    val activeOption: SpaceOption? get() = active?.let { a -> options.firstOrNull { it.id == a.id } }
}


/**
 * SPEC §78: a new chat in a work project asks one thing, shared with the project (default) or private.
 * [blocked] (ERI Chat on iOS, SPEC 614) is the sentence for a server that cannot be reached: it replaces the choice, because the chat needs the server.
 */
@Composable
fun WorkChatVisibilityDialog(
    projectName: String, spaceName: String, showSpace: Boolean, onStart: (private: Boolean) -> Unit, onDismiss: () -> Unit,
    blocked: String? = null,
) {
    val c = BrainTheme.colors
    var private by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.space_new_chat_in, projectName)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (showSpace) Text(spaceName, style = BrainType.meta, color = c.t3)
                if (blocked != null) Text(blocked, style = BrainType.bodySmall, color = c.rose)
                else Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.chip)).clickable { private = !private }.padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(Res.string.space_chat_private), style = BrainType.body, color = c.t1)
                        Text(stringResource(ChatSpaces.visibilityHint(private)),
                            style = BrainType.meta, color = c.t3)
                    }
                    BrainSwitch(private, { private = it })
                }
            }
        },
        confirmButton = { TextButton(enabled = blocked == null, onClick = { onStart(private) }) { Text(stringResource(Res.string.space_new_chat_start)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}

/**
 * SPEC §78: a new project of a work space: a name, nothing of the personal «Appartiene a».
 * [createAsync] (ERI Chat on iOS, SPEC 614) replaces [onCreate]: it returns the reason it failed, or null; the dialog
 * waits for it, shows the reason under the field and closes itself on success. Android leaves it null and closes the dialog in [onCreate].
 */
@Composable
fun NewWorkProjectDialog(
    spaceName: String, onCreate: (String) -> Unit, onDismiss: () -> Unit,
    createAsync: (suspend (name: String) -> String?)? = null,
) {
    val c = BrainTheme.colors
    var name by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = { Text(stringResource(Res.string.new_project)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(spaceName, style = BrainType.meta, color = c.t3)
                OutlinedTextField(name, { name = it; error = null }, singleLine = true,
                    label = { Text(stringResource(Res.string.project_name)) }, modifier = Modifier.fillMaxWidth())
                error?.let { Text(it, style = BrainType.bodySmall, color = c.rose) }
            }
        },
        confirmButton = {
            TextButton(enabled = name.isNotBlank() && !busy, onClick = {
                if (createAsync == null) onCreate(name.trim())
                else {
                    busy = true
                    scope.launch { val e = createAsync(name.trim()); busy = false; if (e == null) onDismiss() else error = e }
                }
            }) { Text(stringResource(Res.string.save)) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}
