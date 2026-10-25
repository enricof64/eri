package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.RadioButton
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
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceProject
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.components.SpaceOption
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.spaceTint
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.launch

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
) {
    companion object {
        /** #30: the project a new work chat goes in without asking: the only one not archived; null = ask. */
        fun autoProject(projects: List<SpaceProject>): SpaceProject? =
            projects.filter { it.status != "archived" }.singleOrNull()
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


/** SPEC §78: a new chat in a work project asks one thing, shared with the project (default) or private. */
@Composable
fun WorkChatVisibilityDialog(projectName: String, spaceName: String, onStart: (private: Boolean) -> Unit, onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    var private by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.space_new_chat_in, projectName)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(spaceName, style = BrainType.meta, color = c.t3)
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(R.string.space_chat_private), style = BrainType.body, color = c.t1)
                        Text(stringResource(if (private) R.string.space_chat_private_hint else R.string.space_chat_shared_hint),
                            style = BrainType.meta, color = c.t3)
                    }
                    BrainSwitch(private, { private = it })
                }
            }
        },
        confirmButton = { TextButton(onClick = { onStart(private) }) { Text(stringResource(R.string.space_new_chat_start)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}

/** SPEC §78: a new project of a work space: a name, nothing of the personal «Appartiene a». */
@Composable
fun NewWorkProjectDialog(spaceName: String, onCreate: (String) -> Unit, onDismiss: () -> Unit) {
    var name by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.space_new_project_in, spaceName)) },
        text = {
            OutlinedTextField(name, { name = it }, singleLine = true,
                label = { Text(stringResource(R.string.project_name)) }, modifier = Modifier.fillMaxWidth())
        },
        confirmButton = { TextButton(enabled = name.isNotBlank(), onClick = { onCreate(name.trim()) }) { Text(stringResource(R.string.save)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}

/**
 * «+ Nuova chat» in a work space (design §7.3, owner decision 3): every work
 * chat lives in a project; asks «A quale progetto?», one project = linked automatically;
 * the last used is pre-selected otherwise; shared with the project by default,
 * «privata» on request (decision 9). «Senza progetto» is a small link, possible but not encouraged.
 */
@Composable
fun NewWorkChatDialog(
    spaces: ChatSpaces,
    onStarted: (conversationId: String) -> Unit,
    onNoProject: () -> Unit,
    onError: (Throwable) -> Unit,
    onDismiss: () -> Unit,
) {
    val space = spaces.active ?: return
    val c = BrainTheme.colors
    val scope = rememberCoroutineScope()
    var projects by remember { mutableStateOf<List<SpaceProject>?>(null) }
    var failed by remember { mutableStateOf<Throwable?>(null) }
    var picked by remember { mutableStateOf<String?>(null) }
    var private by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    LaunchedEffect(space.id) {
        runCatching { spaces.projects(space.id) }
            .onSuccess { list ->
                val active = list.filter { it.status != "archived" }
                projects = active
                picked = spaces.lastProject()?.takeIf { id -> active.any { it.id == id } } ?: active.singleOrNull()?.id
                // #30: auto-start if exactly one non-archived project
                ChatSpaces.autoProject(active)?.let { auto ->
                    busy = true
                    scope.launch {
                        runCatching { spaces.startWorkChat(auto, false) }
                            .onSuccess(onStarted)
                            .onFailure { busy = false; onError(it) }
                    }
                }
            }
            .onFailure { failed = it }
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.space_which_project)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(space.name, style = BrainType.meta, color = c.t3)
                val list = projects
                when {
                    failed != null -> Text(stringResource(R.string.space_projects_failed), style = BrainType.bodySmall, color = c.rose)
                    list == null -> CircularProgressIndicator(Modifier.padding(8.dp))
                    list.isEmpty() -> Text(stringResource(R.string.space_no_projects), style = BrainType.bodySmall, color = c.t2)
                    else -> Column(Modifier.heightIn(max = 280.dp).verticalScroll(rememberScrollState())) {
                        list.forEach { p ->
                            Row(
                                Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).clickable { picked = p.id }.padding(vertical = 2.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                RadioButton(selected = picked == p.id, onClick = { picked = p.id })
                                Text(p.name.ifBlank { p.slug ?: p.id }, style = BrainType.body, color = c.t1)
                            }
                        }
                    }
                }
                Row(Modifier.fillMaxWidth().padding(top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(R.string.space_chat_private), style = BrainType.body, color = c.t1)
                        Text(stringResource(if (private) R.string.space_chat_private_hint else R.string.space_chat_shared_hint),
                            style = BrainType.meta, color = c.t3)
                    }
                    BrainSwitch(private, { private = it })
                }
                Text(stringResource(R.string.space_chat_no_project), style = BrainType.meta, color = c.t3,
                    modifier = Modifier.clip(RoundedCornerShape(8.dp)).clickable { onNoProject() }.padding(vertical = 6.dp))
            }
        },
        confirmButton = {
            val project = projects?.firstOrNull { it.id == picked }
            TextButton(enabled = project != null && !busy, onClick = {
                val pr = project ?: return@TextButton
                busy = true
                scope.launch {
                    runCatching { spaces.startWorkChat(pr, private) }
                        .onSuccess(onStarted)
                        .onFailure { busy = false; onError(it) }
                }
            }) { Text(stringResource(R.string.space_new_chat_start)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}
