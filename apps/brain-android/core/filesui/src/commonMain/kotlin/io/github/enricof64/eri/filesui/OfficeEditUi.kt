// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.EditMode
import io.github.enricof64.eri.files.EditState
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesAction
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesGate
import io.github.enricof64.eri.files.OfficeEditController
import io.github.enricof64.eri.files.OfficeEditing
import io.github.enricof64.eri.files.SpaceRole
import io.github.enricof64.eri.filesui.resources.*
import io.github.enricof64.eri.ui.components.FileBrowserBackHandler
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

/** What the person asked to open in the editor: [item] of [space], to change it or only to look. */
internal class OfficeRequest(val space: String, val item: FileItem, val mode: EditMode)

/**
 * How a screen opens the editor: [open] shows the editor screen on top of everything; [closed] goes up by one every time the editor is
 * left, so a folder knows to reload. Null (no launcher) = this host cannot edit and no entry is offered.
 */
internal class OfficeLauncher(val open: (OfficeRequest) -> Unit, val closed: State<Int>)

internal val LocalOfficeLauncher = staticCompositionLocalOf<OfficeLauncher?> { null }

/** What a row or the preview may offer for [item] in [space]: Edit for a writer, View for a reader, nothing when the host cannot or the kind is not editable. */
internal fun officeOffer(env: FilesEnv, space: String, item: FileItem, role: SpaceRole, launcher: OfficeLauncher?): EditMode? {
    if (launcher == null || !env.local.canEditOffice || item.isDir || !OfficeEditing.editable(item.name)) return null
    val caps = env.backend.capabilities
    return when {
        FilesGate.allowed(FilesAction.EDIT_OFFICE, caps, role) -> EditMode.EDIT
        FilesGate.allowed(FilesAction.VIEW_OFFICE, caps, role) -> EditMode.VIEW
        else -> null
    }
}

/** The role of the caller in [space] from the list the app already holds (read when unknown: never grant by guessing). */
internal fun roleInSpace(env: FilesEnv, space: String): SpaceRole =
    env.repo.cachedSpaces()?.firstOrNull { it.name == space }?.let { FilesGate.roleOf(it) } ?: SpaceRole.READ

/** Wraps the Files screens: provides the launcher, draws the editor over them and the "New version saved" note after it. */
@Composable
internal fun OfficeHost(env: FilesEnv, content: @Composable () -> Unit) {
    var active by remember { mutableStateOf<OfficeRequest?>(null) }
    val closed = remember { mutableStateOf(0) }
    var savedNote by remember { mutableStateOf(false) }
    val launcher = remember(env) { OfficeLauncher({ active = it }, closed) }
    androidx.compose.runtime.CompositionLocalProvider(LocalOfficeLauncher provides launcher) {
        Box(Modifier.fillMaxSize()) {
            content()
            active?.let { req ->
                OfficeEditorScreen(env, req) { saved ->
                    active = null
                    closed.value = closed.value + 1
                    if (saved == true) savedNote = true
                }
            }
            if (savedNote) {
                LaunchedEffect(Unit) { delay(6_000); savedNote = false }
                Box(Modifier.align(Alignment.BottomCenter).padding(bottom = 88.dp)) { Banner(stringResource(Res.string.office_saved), stringResource(Res.string.dialog_ok) to { savedNote = false }) }
            }
        }
    }
}

/** The menu name of a kind of new document. */
internal fun officeKindName(k: OfficeEditing.NewKind): StringResource = when (k) {
    OfficeEditing.NewKind.DOCUMENT -> Res.string.office_new_document
    OfficeEditing.NewKind.SPREADSHEET -> Res.string.office_new_spreadsheet
    OfficeEditing.NewKind.PRESENTATION -> Res.string.office_new_presentation
}

private fun problemText(p: OfficeEditing.Problem): StringResource = when (p) {
    OfficeEditing.Problem.UNSUPPORTED_TYPE -> Res.string.office_problem_unsupported
    OfficeEditing.Problem.TOO_LARGE -> Res.string.office_problem_too_large
    OfficeEditing.Problem.NOT_ALLOWED -> Res.string.office_problem_not_allowed
    OfficeEditing.Problem.UNAVAILABLE -> Res.string.office_problem_unavailable
    OfficeEditing.Problem.BUSY -> Res.string.office_problem_busy
    OfficeEditing.Problem.NOT_FOUND -> Res.string.office_problem_not_found
    OfficeEditing.Problem.NAME_EXISTS -> Res.string.office_problem_name_exists
    OfficeEditing.Problem.OFFLINE -> Res.string.office_problem_offline
    OfficeEditing.Problem.OTHER -> Res.string.office_problem_other
}

/**
 * The editor, full screen: the platform's page for the editor (a WebView) under a one-line bar. Back asks before leaving; leaving asks the
 * editor to save, waits a moment and tells the host whether a new revision exists ([onClose]: true / false, null = could not tell).
 */
@Composable
internal fun OfficeEditorScreen(env: FilesEnv, req: OfficeRequest, onClose: (saved: Boolean?) -> Unit) {
    val scope = rememberCoroutineScope()
    val ctl = remember(req) { OfficeEditController(env.backend, req.space, req.item.id, req.mode, scope, env.nowMs) }
    LaunchedEffect(ctl) { ctl.start() }
    DisposableEffect(ctl) { onDispose { ctl.stop() } }
    val st by ctl.state.collectAsState()
    val editing = req.mode == EditMode.EDIT
    var asking by remember { mutableStateOf(false) }
    var leaving by remember { mutableStateOf(false) }
    var saveTick by remember { mutableStateOf(0) }
    var loaded by remember(ctl) { mutableStateOf(false) }
    var pageFailed by remember(ctl) { mutableStateOf(false) }

    fun leave() {
        if (leaving) return
        leaving = true; asking = false
        scope.launch {
            // ask the editor to save, give it a moment, then look at the item: a second look if the first did not see the new revision yet
            if (editing && st is EditState.Ready) saveTick++
            if (editing && st is EditState.Ready) delay(1_500)
            var saved = if (editing) ctl.savedSinceOpening() else null
            if (editing && saved == false && st is EditState.Ready) { delay(1_500); saved = ctl.savedSinceOpening() }
            ctl.stop()
            onClose(saved)
        }
    }
    fun back() { if (editing && st is EditState.Ready) asking = true else leave() }
    FileBrowserBackHandler(true) { back() }

    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(Modifier.fillMaxSize().screenInsets()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(::back) { Icon(Icons.Rounded.Close, stringResource(Res.string.close)) }
                Column(Modifier.weight(1f)) {
                    Text(req.item.name, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    if (!editing) Text(stringResource(Res.string.office_view_only), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            if (leaving) { Banner(stringResource(Res.string.office_saving)); LinearProgressIndicator(Modifier.fillMaxWidth()) }
            when (val s = st) {
                EditState.Opening -> Column(Modifier.fillMaxWidth().padding(24.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    LinearProgressIndicator(Modifier.fillMaxWidth()); Text(stringResource(Res.string.office_opening))
                }
                is EditState.Failed -> EditorProblem(env, req, stringResource(problemText(s.problem)), s.problem != OfficeEditing.Problem.UNSUPPORTED_TYPE && s.problem != OfficeEditing.Problem.TOO_LARGE && s.problem != OfficeEditing.Problem.NOT_ALLOWED,
                    { ctl.start() }) { leave() }
                is EditState.Ready -> {
                    if (s.renewFailing) Banner(stringResource(Res.string.office_renew_failed))
                    Box(Modifier.fillMaxSize()) {
                        if (pageFailed) EditorProblem(env, req, stringResource(Res.string.office_page_failed), true, { pageFailed = false; loaded = false; ctl.start() }) { leave() }
                        else {
                            env.local.OfficeEditorView(s.load, s.renewed, s.renewCount, saveTick, { loaded = true }, { pageFailed = true }, Modifier.fillMaxSize())
                            if (!loaded) LinearProgressIndicator(Modifier.fillMaxWidth().align(Alignment.TopCenter))
                        }
                    }
                }
            }
        }
    }
    if (asking) AlertDialog(
        onDismissRequest = { asking = false },
        title = { Text(stringResource(Res.string.office_leave_title)) },
        text = { Text(stringResource(Res.string.office_leave_text)) },
        confirmButton = { TextButton({ leave() }) { Text(stringResource(Res.string.office_leave)) } },
        dismissButton = { TextButton({ asking = false }) { Text(stringResource(Res.string.office_keep_editing)) } },
    )
}

/** A failure of the editor, in the person's words, with the way out: try again (when it can help), another app, or close. */
@Composable
private fun EditorProblem(env: FilesEnv, req: OfficeRequest, text: String, canRetry: Boolean, onRetry: () -> Unit, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxWidth().padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(text, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyLarge)
        if (canRetry) Button(onRetry) { Text(stringResource(Res.string.retry)) }
        // the same path as "Open with" of the details card: a local copy, then the system chooser
        if (env.local !== NoLocalFiles) OutlinedButton({
            scope.launch {
                val h = runCatching { env.local.fetch(env.backend, req.space, req.item) {} }.getOrNull()
                if (h != null) env.local.openWith(h, req.item.name)
            }
        }) { Text(stringResource(Res.string.office_open_other)) }
        TextButton(onClose) { Text(stringResource(Res.string.close)) }
    }
}

/** "New document / spreadsheet / presentation": the name box (the extension is added), then the server makes the blank file. A taken name stays in the box with its message. */
@Composable
internal fun NewOfficeDialog(env: FilesEnv, space: String, parent: String?, kind: OfficeEditing.NewKind, onDismiss: () -> Unit, onCreated: (FileItem) -> Unit) {
    val scope = rememberCoroutineScope()
    val kindName = stringResource(officeKindName(kind))
    val base = stringResource(when (kind) {
        OfficeEditing.NewKind.DOCUMENT -> Res.string.office_default_document
        OfficeEditing.NewKind.SPREADSHEET -> Res.string.office_default_spreadsheet
        OfficeEditing.NewKind.PRESENTATION -> Res.string.office_default_presentation
    })
    var name by remember { mutableStateOf(base) }
    var busy by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf<OfficeEditing.Problem?>(null) }
    fun create() {
        busy = true; problem = null
        scope.launch {
            try { onCreated(env.backend.newOfficeDocument(space, OfficeEditing.withExtension(name, kind), parent)) }
            catch (e: FilesError) { problem = OfficeEditing.problemOf(e) }
            busy = false
        }
    }
    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = { Text(stringResource(Res.string.office_new_title, kindName)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(name, { name = it; problem = null }, singleLine = true, enabled = !busy, isError = problem != null, label = { Text(stringResource(Res.string.name_label)) }, supportingText = problem?.let { p -> { Text(stringResource(problemText(p))) } })
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
            }
        },
        confirmButton = { TextButton({ create() }, enabled = name.isNotBlank() && !busy) { Text(stringResource(Res.string.office_create)) } },
        dismissButton = { TextButton(onDismiss, enabled = !busy) { Text(stringResource(Res.string.dialog_cancel)) } },
    )
}
