// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.material.icons.rounded.Delete
import androidx.compose.foundation.shape.RoundedCornerShape
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.components.BrainEmptyState
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.heading
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.heightIn
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import io.github.enricof64.eri.ui.components.BrainIconAction
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.material.icons.rounded.CreateNewFolder
import androidx.compose.material.icons.rounded.History
import androidx.compose.material.icons.rounded.Inbox
import androidx.compose.material.icons.rounded.Search
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.width
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import io.github.enricof64.eri.files.DestinationCodec
import kotlinx.coroutines.delay
import io.github.enricof64.eri.files.Destination
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesAction
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesGate
import io.github.enricof64.eri.files.FilesLoad
import io.github.enricof64.eri.files.FolderMembers
import io.github.enricof64.eri.files.FolderPicker
import io.github.enricof64.eri.files.FolderSharingController
import io.github.enricof64.eri.files.IncomingFile
import io.github.enricof64.eri.files.OpIds
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.SpaceRole
import io.github.enricof64.eri.files.TrashController
import io.github.enricof64.eri.files.TrashEntry
import io.github.enricof64.eri.files.WriteController
import io.github.enricof64.eri.files.WriteResult
import io.github.enricof64.eri.filesui.resources.*
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.components.BrainTopBar
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

internal val FullScreen = DialogProperties(usePlatformDefaultWidth = false)

// ---------------------------------------------------------------------------------------------- folder picker

/** A one-tap row above the picker: "To sort", the last destination. */
internal class PickerShortcut(val icon: androidx.compose.ui.graphics.vector.ImageVector, val title: String, val hint: String, val onClick: () -> Unit)

/**
 * Choose a place: spaces first (only where the person can write), then folders. One composable for "move to..." and for the
 * destination of a file sent from another app (reusable by the other apps: it needs a [FolderPicker] and nothing else).
 * With [searchable] a field finds spaces AND folders by name (with their path), [shortcuts] sit on top, and where the picker has a
 * writer a "New folder" button makes a folder in the place shown and selects it.
 */
@Composable
internal fun FolderPickerContent(
    picker: FolderPicker, confirm: String, onBack: () -> Unit, onChoose: (Destination, List<String>) -> Unit, note: String? = null,
    searchable: Boolean = false, shortcuts: List<PickerShortcut> = emptyList(),
) {
    val scope = rememberCoroutineScope()
    val state by picker.state.collectAsState()
    LaunchedEffect(picker) { picker.start() }
    val dest = picker.destination
    var query by rememberSaveable { mutableStateOf("") }
    var found by remember { mutableStateOf<FolderPicker.Found?>(null) }
    var searching by remember { mutableStateOf(false) }
    var retrySearch by remember { mutableStateOf(0) }
    var naming by remember { mutableStateOf(false) }
    var waiting by remember { mutableStateOf<FolderPicker.Create.Waiting?>(null) }
    var createError by remember { mutableStateOf<FilesError?>(null) }
    if (searchable) LaunchedEffect(query, retrySearch) {
        found = null
        if (query.isBlank()) { searching = false; return@LaunchedEffect }
        searching = true
        delay(300)   // one request per pause in typing, not per key
        found = picker.searchFolders(query)
        searching = false
    }
    fun handle(r: FolderPicker.Create) {
        when (r) {
            is FolderPicker.Create.Created, is FolderPicker.Create.MadeElsewhere -> { waiting = null; createError = null }
            is FolderPicker.Create.Failed -> { waiting = null; createError = r.error }
            is FolderPicker.Create.Waiting -> { waiting = r; createError = null }
        }
    }
    // a folder whose answer was lost: the SAME operation is asked about (never sent twice) until the server says
    waiting?.let { w ->
        LaunchedEffect(w.op.opId) {
            while (true) {
                delay(WAITING_RETRY_MS)
                val r = picker.settleCreate(w)
                if (r !is FolderPicker.Create.Waiting) { handle(r); break }
            }
        }
    }
    val inboxTitle = stringResource(Res.string.sort_title)
    Column(Modifier.fillMaxSize()) {
        BrainTopBar(
            dest?.let { if (it.path.isEmpty()) it.title else it.path } ?: stringResource(Res.string.picker_choose_space),
            onBack = { scope.launch { if (!picker.up()) onBack() } }, backLabel = stringResource(Res.string.back),
        )
        note?.let { Text(it, style = BrainType.bodySmall, color = BrainTheme.colors.t2, modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp)) }
        if (state.loading) LinearProgressIndicator(Modifier.fillMaxWidth())
        state.error?.let { ErrorBox(it) { scope.launch { picker.refresh() } } }
        if (searchable && query.isBlank()) for (sc in shortcuts) {
            ListItem(
                headlineContent = { Text(sc.title, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                supportingContent = { Text(sc.hint, maxLines = 2, overflow = TextOverflow.Ellipsis) },
                leadingContent = { Icon(sc.icon, null, tint = MaterialTheme.colorScheme.primary) },
                modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp).clickable(onClick = sc.onClick),
            )
        }
        if (searchable) OutlinedTextField(
            query, { query = it }, singleLine = true, leadingIcon = { Icon(Icons.Rounded.Search, null) },
            label = { Text(stringResource(Res.string.share_in_search)) },
            modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp),
        )
        Column(Modifier.weight(1f)) {
            if (searchable && query.isNotBlank()) {
                val f = found
                val spaceRows = remember(picker.writable, query, inboxTitle) { io.github.enricof64.eri.files.SpaceChoices.build(picker.writable, null, false, query, inboxTitle) }
                SpaceChoiceList(picker.writable, null, inbox = false, selected = null, externalQuery = query,
                    onPick = { c -> c.space?.let { sp -> scope.launch { picker.openSpace(sp); query = "" } } },
                    extra = {
                        item(key = "f-head") {
                            if (searching) Text(stringResource(Res.string.share_in_searching), Modifier.padding(16.dp).semantics { liveRegion = LiveRegionMode.Polite }, color = BrainTheme.colors.t2)
                        }
                        when (f) {
                            is FolderPicker.Found.Folders -> {
                                if (f.entries.isNotEmpty()) item(key = "f-title") {
                                    Text(stringResource(Res.string.share_in_folders), style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        modifier = Modifier.padding(start = 16.dp, top = 12.dp, bottom = 4.dp).semantics { heading() })
                                }
                                items(f.entries, key = { "f-" + it.item.space + "/" + it.item.id }) { e ->
                                    val sp = e.item.space ?: dest?.space ?: picker.writable.singleOrNull()?.name.orEmpty()
                                    val where = listOf(io.github.enricof64.eri.files.SpaceChoices.readableName(sp)) + io.github.enricof64.eri.files.FilePath.split(e.path).dropLast(1)
                                    ListItem(
                                        headlineContent = { Text(e.item.name, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleMedium) },
                                        supportingContent = { Text(where.joinToString(" \u203A "), maxLines = 1, overflow = TextOverflow.Ellipsis) },
                                        leadingContent = { Icon(Icons.Rounded.Folder, null) },
                                        modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp).clickable { scope.launch { picker.goTo(e); query = "" } },
                                    )
                                }
                                if (f.offline) item(key = "f-off") { Text(stringResource(Res.string.share_in_offline_results), Modifier.padding(16.dp), style = BrainType.bodySmall, color = BrainTheme.colors.t2) }
                                if (f.entries.isEmpty() && spaceRows.isEmpty() && !searching) item(key = "f-none") {
                                    Text(stringResource(Res.string.share_in_no_results), Modifier.padding(24.dp).semantics { liveRegion = LiveRegionMode.Polite }, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                            is FolderPicker.Found.Failed -> item(key = "f-err") { ErrorBox(f.error) { retrySearch++ } }
                            null -> Unit
                        }
                    },
                )
            } else if (dest == null) {
                SpaceChoiceList(picker.writable, null, inbox = false, selected = null, onPick = { c -> c.space?.let { sp -> scope.launch { picker.openSpace(sp) } } })
            } else {
                val folders = picker.folders
                if (!state.loading && state.error == null && folders.isEmpty()) Text(stringResource(Res.string.picker_no_folders), Modifier.padding(24.dp), color = BrainTheme.colors.t2)
                LazyColumn {
                    items(folders, key = { it.item.id }) { e ->
                        val off = picker.isDisabled(e)
                        ListItem(
                            headlineContent = { Text(e.item.name, maxLines = 1, overflow = TextOverflow.Ellipsis, color = if (off) BrainTheme.colors.t2 else MaterialTheme.colorScheme.onSurface) },
                            supportingContent = if (off) ({ Text(stringResource(Res.string.picker_disabled_hint)) }) else null,
                            leadingContent = { Icon(Icons.Rounded.Folder, null) },
                            modifier = Modifier.clickable(enabled = !off) { scope.launch { picker.open(e) } },
                        )
                    }
                }
            }
        }
        HorizontalDivider()
        waiting?.let { w ->
            Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp).semantics { liveRegion = LiveRegionMode.Polite }) {
                Text(w.name, style = BrainType.label)
                Text(stringResource(Res.string.write_waiting), color = MaterialTheme.colorScheme.onSurfaceVariant)
                Text(stringResource(Res.string.share_in_new_folder_keep), color = MaterialTheme.colorScheme.onSurfaceVariant)
                TextButton({ scope.launch { handle(picker.settleCreate(w)) } }, Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.write_try_now)) }
            }
        }
        createError?.let { Text(stringResource(errorTextResource(it)), Modifier.padding(horizontal = 16.dp, vertical = 8.dp).semantics { liveRegion = LiveRegionMode.Polite }, color = MaterialTheme.colorScheme.error) }
        if (picker.canCreateHere && waiting == null) TextButton({ createError = null; naming = true }, Modifier.padding(horizontal = 8.dp).heightIn(min = 48.dp)) {
            Icon(Icons.Rounded.CreateNewFolder, null); Spacer(Modifier.width(8.dp)); Text(stringResource(Res.string.action_new_folder))
        }
        Button({ dest?.let { onChoose(it, picker.names) } }, enabled = dest != null && picker.canChooseHere && !state.loading && state.error == null, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).padding(16.dp)) { Text(confirm) }
    }
    if (naming) NameDialog(stringResource(Res.string.action_new_folder), "", { naming = false }) { name ->
        naming = false
        scope.launch { handle(picker.createFolder(name)) }
    }
}

/** "Move to...": a full-screen picker locked to the space of [item]; the moved folder and everything below it cannot be chosen. */
@Composable
internal fun MoveDialog(env: FilesEnv, space: String, item: FileItem, fromPath: String, spaces: List<Space>, onDismiss: () -> Unit, onChosen: (Destination, List<String>) -> Unit) {
    val picker = remember(item.id) {
        FolderPicker(env.repo, spaces, lockedSpace = space, disabled = { _, p -> item.isDir && io.github.enricof64.eri.files.FilePath.isInside(p, fromPath) }, now = env.nowMs)
    }
    Dialog(onDismiss, FullScreen) {
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.screenInsets()) {
                BrainTopBar(stringResource(Res.string.move_title, item.name), onBack = onDismiss, backLabel = stringResource(Res.string.back))
                FolderPickerContent(picker, stringResource(Res.string.move_here), onDismiss, onChosen)
            }
        }
    }
}


// ---------------------------------------------------------------------------------------------- trash screen

@Composable
internal fun TrashScreen(env: FilesEnv, space: String, role: SpaceRole, onClose: () -> Unit, onChanged: () -> Unit) {
    val scope = rememberCoroutineScope()
    val caps = env.backend.capabilities
    val writer = remember(env, space) { WriteController(env.backend, space, { OpIds.newId() }, { env.nowMs() / 1000 }, env.names) }
    val ctl = remember(env, space) { TrashController(env.backend, space, writer) }
    var listing by remember { mutableStateOf<TrashController.Listing?>(null) }
    var notice by remember { mutableStateOf<WriteNotice?>(null) }
    var confirm by remember { mutableStateOf<TrashConfirm?>(null) }
    var reload by remember { mutableStateOf(0) }
    LaunchedEffect(ctl, reload) { listing = ctl.list() }
    fun run(call: suspend () -> WriteResult) {
        scope.launch {
            when (val r = call()) {
                is WriteResult.Done -> { notice = null; onChanged() }
                is WriteResult.Failed -> notice = WriteNotice.Failed(r.error)
                is WriteResult.Unknown -> { notice = WriteNotice.Unknown(r.op); onChanged() }
            }
            reload++
        }
    }
    val canRestore = FilesGate.allowed(FilesAction.RESTORE_TRASH, caps, role)
    val canPurge = FilesGate.allowed(FilesAction.PURGE_TRASH_ITEM, caps, role)
    val canEmpty = FilesGate.allowed(FilesAction.EMPTY_TRASH, caps, role)
    Dialog(onClose, FullScreen) {
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize().screenInsets()) {
                BrainTopBar(stringResource(Res.string.trash_title), onBack = onClose, backLabel = stringResource(Res.string.back), actions = {
                    val has = (listing as? TrashController.Listing.Ready)?.entries?.isNotEmpty() == true
                    if (canEmpty && has) TextButton({ confirm = TrashConfirm.Empty }) { Text(stringResource(Res.string.trash_empty_action)) }
                })
                notice?.let { n -> WriteNoticeBox(n, { op -> run { writer.settle(op) } }) { notice = null } }
                when (val l = listing) {
                    null -> LinearProgressIndicator(Modifier.fillMaxWidth())
                    is TrashController.Listing.Failed -> ErrorBox(l.error) { reload++ }
                    is TrashController.Listing.Ready -> {
                        if (l.entries.isEmpty()) BrainEmptyState(Icons.Rounded.Delete, stringResource(Res.string.trash_empty_state))
                        LazyColumn(Modifier.weight(1f)) {
                            items(l.entries, key = { it.id }) { e -> TrashRow(e, canRestore, canPurge, { run { ctl.restore(e) } }, { confirm = TrashConfirm.One(e) }) }
                        }
                        if (l.entries.isNotEmpty() && !canPurge) Text(stringResource(Res.string.trash_kept_note), style = BrainType.bodySmall, color = BrainTheme.colors.t2, modifier = Modifier.padding(16.dp))
                    }
                }
            }
        }
    }
    when (val c = confirm) {
        null -> Unit
        TrashConfirm.Empty -> ConfirmDialog(stringResource(Res.string.trash_empty_confirm), stringResource(Res.string.trash_empty_action), { confirm = null }) { confirm = null; run { ctl.empty() } }
        is TrashConfirm.One -> ConfirmDialog(stringResource(Res.string.trash_delete_confirm, TrashController.title(c.entry)), stringResource(Res.string.trash_delete_forever), { confirm = null }) { confirm = null; run { ctl.purge(c.entry) } }
    }
}

private sealed interface TrashConfirm {
    data object Empty : TrashConfirm
    data class One(val entry: TrashEntry) : TrashConfirm
}

@Composable
private fun TrashRow(e: TrashEntry, canRestore: Boolean, canPurge: Boolean, onRestore: () -> Unit, onPurge: () -> Unit) {
    val place = TrashController.place(e)
    var menu by remember { mutableStateOf(false) }
    ListItem(
        headlineContent = { Text(TrashController.title(e), maxLines = 1, overflow = TextOverflow.Ellipsis) },
        supportingContent = { Text(if (place.isEmpty()) stringResource(Res.string.trash_from_top) else stringResource(Res.string.trash_from, place), maxLines = 1, overflow = TextOverflow.Ellipsis) },
        leadingContent = { Icon(if (e.isDir) Icons.Rounded.Folder else Icons.Rounded.Description, null) },
        trailingContent = if (canRestore || canPurge) ({
            Row(verticalAlignment = Alignment.CenterVertically) {
                // one button: the way back. "Delete for good" is behind the menu, away from it
                if (canRestore) TextButton(onRestore, Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.trash_restore)) }
                if (canPurge) Box {
                    BrainIconAction(Icons.Rounded.MoreVert, stringResource(Res.string.more_actions), { menu = true })
                    DropdownMenu(menu, { menu = false }) {
                        DropdownMenuItem({ Text(stringResource(Res.string.trash_delete_forever)) }, { menu = false; onPurge() })
                    }
                }
            }
        }) else null,
    )
}

/** From the spaces list: the trash is per space, so the person says which one. */
@Composable
internal fun TrashSpacePicker(names: List<String>, onDismiss: () -> Unit, onPick: (String) -> Unit) {
    AlertDialog(
        onDismiss,
        title = { Text(stringResource(Res.string.trash_pick_space)) },
        text = { Column { for (n in names) TextButton({ onPick(n) }, Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Text(n, Modifier.fillMaxWidth()) } } },
        confirmButton = {},
        dismissButton = { TextButton(onDismiss) { Text(stringResource(Res.string.dialog_cancel)) } },
    )
}

// ---------------------------------------------------------------------------------------------- share one folder

@Composable
internal fun FolderShareDialog(env: FilesEnv, space: String, folder: FileItem, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    val ctl = remember(env, space, folder.id) { FolderSharingController(env.backend, space, folder.id) }
    var sheet by remember { mutableStateOf<FolderSharingController.Sheet?>(null) }
    var reload by remember { mutableStateOf(0) }
    var who by remember { mutableStateOf("") }
    var role by remember { mutableStateOf(SpaceRole.READ) }
    var message by remember { mutableStateOf<String?>(null) }
    var failure by remember { mutableStateOf<FilesError?>(null) }
    LaunchedEffect(ctl, reload) { sheet = ctl.load() }
    val noEffect = stringResource(Res.string.share_folder_no_effect, who.trim().lowercase())
    val invalid = stringResource(Res.string.share_folder_invalid)
    val invalidEmail = stringResource(Res.string.share_folder_invalid_email)
    val offered = stringResource(Res.string.share_folder_offered)
    var note by remember { mutableStateOf<String?>(null) }
    Dialog(onClose, FullScreen) {
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize().screenInsets()) {
                BrainTopBar(stringResource(Res.string.share_folder_title, folder.name), onBack = onClose, backLabel = stringResource(Res.string.back))
                Text(stringResource(Res.string.share_folder_note), style = BrainType.bodySmall, color = BrainTheme.colors.t2, modifier = Modifier.padding(horizontal = 16.dp))
                when (val s = sheet) {
                    null -> LinearProgressIndicator(Modifier.fillMaxWidth())
                    is FolderSharingController.Sheet.Failed -> ErrorBox(s.error) { reload++ }
                    is FolderSharingController.Sheet.Ready -> SheetBody(s.members, onRevoke = { m ->
                        scope.launch {
                            when (val o = ctl.revoke(m)) {
                                FolderSharingController.Outcome.Done -> { failure = null; message = null }
                                is FolderSharingController.Outcome.Failed -> failure = o.error
                                else -> Unit
                            }
                            reload++
                        }
                    })
                }
                message?.let { Text(it, color = MaterialTheme.colorScheme.error, style = BrainType.bodySmall, modifier = Modifier.padding(horizontal = 16.dp)) }
                note?.let { Text(it, color = MaterialTheme.colorScheme.primary, style = BrainType.bodySmall, modifier = Modifier.padding(horizontal = 16.dp)) }
                failure?.let { Text(stringResource(errorTextResource(it)), color = MaterialTheme.colorScheme.error, style = BrainType.bodySmall, modifier = Modifier.padding(horizontal = 16.dp)) }
                val ready = (sheet as? FolderSharingController.Sheet.Ready)?.members
                if (ready != null) Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(who, { who = it }, singleLine = true, label = { Text(stringResource(Res.string.share_folder_person)) }, shape = RoundedCornerShape(Radii.field), modifier = Modifier.fillMaxWidth())
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                        FilterChip(role == SpaceRole.READ, { role = SpaceRole.READ }, { Text(stringResource(Res.string.role_read)) })
                        FilterChip(role == SpaceRole.WRITE, { role = SpaceRole.WRITE }, { Text(stringResource(Res.string.role_write)) })
                    }
                    Button({
                        scope.launch {
                            message = null; failure = null; note = null
                            when (val o = ctl.grant(ready, who, role)) {
                                FolderSharingController.Outcome.Done -> { who = ""; reload++ }
                                FolderSharingController.Outcome.Offered -> { who = ""; reload++; note = offered }
                                is FolderSharingController.Outcome.NoEffect -> message = noEffect
                                is FolderSharingController.Outcome.Invalid -> message = if ('@' in who) invalidEmail else invalid
                                is FolderSharingController.Outcome.Failed -> failure = o.error
                            }
                        }
                    }, enabled = who.isNotBlank()) { Text(stringResource(Res.string.share_folder_grant)) }
                }
            }
        }
    }
}

@Composable
private fun SheetBody(m: FolderMembers, onRevoke: (String) -> Unit) {
    LazyColumn(Modifier.fillMaxWidth()) {
        item { Text(stringResource(Res.string.share_folder_direct), style = BrainType.cardTitle, modifier = Modifier.padding(16.dp)) }
        if (m.members.isEmpty()) item { Text(stringResource(Res.string.share_folder_nobody), Modifier.padding(horizontal = 16.dp), color = BrainTheme.colors.t2) }
        items(m.members, key = { "d-" + it.member }) { g ->
            ListItem(
                headlineContent = { Text(g.member) },
                supportingContent = { Text(roleLabel(g.spaceRole)) },
                trailingContent = { TextButton({ onRevoke(g.member) }) { Text(stringResource(Res.string.share_folder_remove)) } },
            )
        }
        if (m.inherited.isNotEmpty()) item { Text(stringResource(Res.string.share_folder_inherited), style = BrainType.cardTitle, modifier = Modifier.padding(16.dp)) }
        items(m.inherited, key = { "i-" + it.member + "-" + it.role + "-" + (it.viaFolderName ?: "space") }) { g ->
            val via = if (g.viaSpace) stringResource(Res.string.share_folder_via_space) else stringResource(Res.string.share_folder_via_folder, g.viaFolderName.orEmpty())
            ListItem(headlineContent = { Text(g.member) }, supportingContent = { Text(roleLabel(g.spaceRole) + " · " + via) })
        }
    }
}

@Composable
private fun roleLabel(r: SpaceRole) = stringResource(when (r) { SpaceRole.OWNER -> Res.string.role_owner; SpaceRole.WRITE -> Res.string.role_write; SpaceRole.READ -> Res.string.role_read })

// ---------------------------------------------------------------------------------------------- share sheet: "Send to ERI Files"

/**
 * The screen a file sent from another app lands on: choose the space and folder (or one tap: To sort, or the last place used), then the
 * files are queued (the platform already copied them to private storage: [files] are readable on their own), the worker takes over and
 * the screen follows it (received, in queue, sending, uploaded, or what went wrong). Nothing is sent until the person chooses.
 * [openFolder] opens the destination in ERI Files; [lastDestination] / [rememberDestination] keep the last normal choice between sends.
 */
@Composable
fun ShareToFilesScreen(
    env: FilesEnv, files: List<IncomingFile>,
    lastDestination: Destination? = null, rememberDestination: (Destination) -> Unit = {},
    openFolder: ((Destination) -> Unit)? = null, reduceMotion: Boolean = false,
    onFinished: () -> Unit,
) {
    // where the platform has no background worker (iOS) nobody else runs the queue while this screen is up; with a worker this only wakes it
    UploadPump(env)
    var spaces by remember { mutableStateOf<FilesLoad<List<Space>>?>(null) }
    var reload by remember { mutableStateOf(0) }
    var message by remember { mutableStateOf<String?>(null) }
    // once queued, never again: a double tap or a rotation (the activity still holds the same intent) must not queue a second copy
    var sent by rememberSaveable { mutableStateOf(false) }
    var sentDest by rememberSaveable { mutableStateOf<String?>(null) }
    var sentIds by rememberSaveable { mutableStateOf("") }
    var sortChecked by remember { mutableStateOf(false) }
    var sortAvailable by remember { mutableStateOf(false) }
    var sortFailed by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(env, reload) { spaces = env.repo.spaces() }
    LaunchedEffect(env) { sortAvailable = env.uploads != null && runCatching { env.backend.sortStatus() }.getOrNull() != null; sortChecked = true }
    val demoText = stringResource(Res.string.share_in_demo)
    val sortTitle = stringResource(Res.string.sort_title)
    fun queue(d: Destination, names: List<String>) {
        val up = env.uploads
        if (up == null) message = demoText
        else if (!sent) {
            sent = true
            sentDest = DestinationCodec.encode(d)
            sentIds = up.enqueueIncomingJobs(d.space, d.path, files, names).joinToString("\u0001") { it.localId }
            env.kickUploads?.invoke()
        }
    }
    Surface(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize().screenInsets()) {
            Text(stringResource(Res.string.share_in_title), style = BrainType.topBarTitle, modifier = Modifier.padding(start = 16.dp, top = 16.dp, end = 16.dp).semantics { heading() })
            Text(stringResource(Res.string.share_in_count, files.size), style = BrainType.bodySmall, color = BrainTheme.colors.t2, modifier = Modifier.padding(horizontal = 16.dp))
            if (files.isEmpty()) { Text(stringResource(Res.string.share_in_none), Modifier.padding(24.dp)); TextButton(onFinished, Modifier.padding(8.dp).heightIn(min = 48.dp)) { Text(stringResource(Res.string.close)) }; return@Column }
            val dest = DestinationCodec.decode(sentDest)
            if (sent && dest != null) {
                ShareStatus(env, files, dest, sentIds.split('\u0001').filter { it.isNotEmpty() }, reduceMotion, onFinished, openFolder)
                return@Column
            }
            if (message != null) {
                Text(message!!, Modifier.padding(24.dp))
                TextButton(onFinished, Modifier.padding(8.dp).heightIn(min = 48.dp)) { Text(stringResource(Res.string.close)) }
                return@Column
            }
            when (val l = spaces) {
                null -> LinearProgressIndicator(Modifier.fillMaxWidth())
                is FilesLoad.Failed -> ErrorBox(l.error) { reload++ }
                is FilesLoad.Ready -> {
                    val picker = remember(l.data) {
                        FolderPicker(env.repo, l.data, now = env.nowMs, writerFor = { sp -> WriteController(env.backend, sp, { OpIds.newId() }, { env.nowMs() / 1000 }, env.names) })
                    }
                    val last = remember(lastDestination, picker) { lastDestination?.takeIf { d -> picker.writable.any { it.name == d.space } } }
                    val shortcuts = buildList {
                        if (sortChecked && sortAvailable) add(PickerShortcut(Icons.Rounded.Inbox, stringResource(Res.string.share_sort_action, sortTitle), stringResource(Res.string.share_quick_sort_hint)) {
                            scope.launch {
                                // the To sort folder is made on demand (once) when a file is about to be put there on purpose
                                val f = io.github.enricof64.eri.files.SortController(env.backend).open()
                                if (f == null) sortFailed = true
                                else queue(Destination(f.space, f.id, f.path, f.name.ifBlank { sortTitle }), emptyList())
                            }
                        })
                        if (last != null) add(PickerShortcut(Icons.Rounded.History, stringResource(Res.string.share_quick_last), destinationText(last)) { queue(last, emptyList()); rememberDestination(last) })
                    }
                    if (sortFailed) Text(stringResource(Res.string.share_quick_sort_unavailable), Modifier.padding(horizontal = 16.dp, vertical = 4.dp).semantics { liveRegion = LiveRegionMode.Polite }, color = MaterialTheme.colorScheme.error)
                    FolderPickerContent(picker, stringResource(Res.string.share_in_here), onFinished, { d, names -> queue(d, names); rememberDestination(d) }, searchable = true, shortcuts = shortcuts)
                }
            }
        }
    }
}

/** "Nova > Taxes > 2026": the readable name of the space, then the folders. */
@Composable
internal fun destinationText(d: Destination): String =
    (listOf(io.github.enricof64.eri.files.SpaceChoices.readableName(d.space)) + io.github.enricof64.eri.files.FilePath.split(d.path)).joinToString(" \u203A ")
