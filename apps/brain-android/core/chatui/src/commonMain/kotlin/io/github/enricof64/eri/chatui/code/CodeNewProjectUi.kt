package io.github.enricof64.eri.chatui.code

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.composer.Chip
import io.github.enricof64.eri.chatui.panel.PanelPageHeader
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.NewProjectFormError
import io.github.enricof64.eri.shared.history.NewProjectKind
import io.github.enricof64.eri.shared.history.NewProjectPhase
import io.github.enricof64.eri.shared.history.NewProjectUi
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

/**
 * «New project» (SPEC §112, same fields and words as Android): from scratch (a new repository on a forge), from a fork, or a local
 * folder; the space it lands in, the connection, the options of the kind, and optionally a first session with its task. The
 * creation can wait for an approval: the card here answers it behind the device unlock (never an «Approve» without a lock).
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun CodeNewProjectPage(controller: CodeController, np: NewProjectUi) {
    val c = BrainTheme.colors
    val f = np.form
    val editable = np.phase == NewProjectPhase.FORM || np.phase == NewProjectPhase.ERROR
    Column(Modifier.fillMaxSize().background(c.bg)) {
        PanelPageHeader(stringResource(Res.string.codeui_np_title), controller::closeNewProject)
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                NewProjectKind.entries.forEach { k ->
                    val label = stringResource(when (k) {
                        NewProjectKind.SCRATCH -> Res.string.codeui_np_kind_scratch
                        NewProjectKind.FORK -> Res.string.codeui_np_kind_fork
                        NewProjectKind.LOCAL -> Res.string.codeui_np_kind_local
                    })
                    Chip(label, selected = f.kind == k, onClick = { controller.editNewProject { it.copy(kind = k) } }, description = label, enabled = editable)
                }
            }
            // SPEC §126: «Where» only with the personal space and at least one work space
            if (np.showSpaceRow) {
                Text(stringResource(Res.string.codeui_np_space), style = BrainType.label, color = c.t2)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    np.spaces.forEach { sp ->
                        val label = if (sp.isWork) sp.name.ifBlank { sp.id } else stringResource(Res.string.codeui_np_space_personal)
                        Chip(label, selected = f.spaceId == sp.id, onClick = { controller.selectNewProjectSpace(sp.id) }, description = label, enabled = editable)
                    }
                }
            }
            if (f.kind == NewProjectKind.FORK) Field(f.sourceUrl, Res.string.codeui_np_source_url, editable, hint = stringResource(Res.string.codeui_np_source_url_hint)) { v ->
                controller.editNewProject { it.copy(sourceUrl = v.trim()) }
            }
            Field(f.name, Res.string.codeui_np_name, editable,
                hint = if (f.kind == NewProjectKind.FORK) io.github.enricof64.eri.shared.history.NewProjectFormLogic.repoNameFromUrl(f.sourceUrl)
                else stringResource(Res.string.codeui_np_name_hint)) { v -> controller.editNewProject { it.copy(name = v.trim()) } }
            Field(f.description, Res.string.codeui_np_description, editable, singleLine = false) { v -> controller.editNewProject { it.copy(description = v.take(350)) } }
            if (f.kind != NewProjectKind.LOCAL) {
                Text(stringResource(Res.string.codeui_np_connection), style = BrainType.label, color = c.t2)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    np.connections.forEach { k ->
                        val label = listOfNotNull(k.label.ifBlank { k.provider }, k.login).joinToString(" · ")
                        Chip(label, selected = f.connectionId == k.id, onClick = { controller.editNewProject { it.copy(connectionId = k.id) } }, description = label, enabled = editable)
                    }
                }
            }
            // SPEC §126: linking a connection to a space is a web action: the page only says so
            if (np.showUnlinkedHint) {
                val space = np.spaces.firstOrNull { it.id == f.spaceId }?.name?.ifBlank { null } ?: f.spaceId.orEmpty()
                val conn = np.unlinkedConnections.firstOrNull()?.label.orEmpty().ifEmpty { stringResource(Res.string.codeui_np_unlinked_fallback) }
                Text(stringResource(Res.string.codeui_np_not_linked, conn, space), style = BrainType.bodySmall, color = c.rose)
            }
            if (f.kind == NewProjectKind.SCRATCH) {
                Field(f.repoOwner.orEmpty(), Res.string.codeui_np_repo_owner, editable) { v -> controller.editNewProject { it.copy(repoOwner = v.trim().ifEmpty { null }) } }
                Toggle(Res.string.codeui_np_private, f.private, editable) { v -> controller.editNewProject { it.copy(private = v) } }
                Field(f.license.orEmpty(), Res.string.codeui_np_license, editable) { v -> controller.editNewProject { it.copy(license = v.trim().ifEmpty { null }) } }
                Field(f.gitignore.orEmpty(), Res.string.codeui_np_gitignore, editable) { v -> controller.editNewProject { it.copy(gitignore = v.trim().ifEmpty { null }) } }
            }
            if (f.kind == NewProjectKind.LOCAL) {
                Toggle(Res.string.codeui_np_git_init, f.gitInit, editable) { v -> controller.editNewProject { it.copy(gitInit = v) } }
                Toggle(Res.string.codeui_np_brain_project, f.brainProject, editable) { v -> controller.editNewProject { it.copy(brainProject = v) } }
            }
            Toggle(Res.string.codeui_np_open_session, f.openSession, editable) { v -> controller.editNewProject { it.copy(openSession = v) } }
            if (f.openSession) Field(f.task, Res.string.codeui_np_task, editable, hint = stringResource(Res.string.codeui_np_task_hint), singleLine = false) { v ->
                controller.editNewProject { it.copy(task = v) }
            }
            np.formError?.let { Text(stringResource(formErrorRes(it)), style = BrainType.bodySmall, color = c.rose) }
            PhaseFooter(controller, np)
        }
    }
}

private fun formErrorRes(e: NewProjectFormError): StringResource = when (e) {
    NewProjectFormError.NAME_REQUIRED -> Res.string.codeui_np_error_name_required
    NewProjectFormError.NAME_INVALID -> Res.string.codeui_np_error_name_invalid
    NewProjectFormError.SOURCE_REQUIRED -> Res.string.codeui_np_error_source_required
    NewProjectFormError.CONNECTION_REQUIRED -> Res.string.codeui_np_error_connection_required
    NewProjectFormError.SESSION_NEEDS_GIT -> Res.string.codeui_np_error_session_needs_git
}

@Composable
private fun PhaseFooter(controller: CodeController, np: NewProjectUi) {
    val c = BrainTheme.colors
    when (np.phase) {
        NewProjectPhase.FORM -> BrainButton(stringResource(Res.string.codeui_np_button), onClick = controller::submitNewProject, height = 50.dp, modifier = Modifier.fillMaxWidth())
        NewProjectPhase.SUBMITTING, NewProjectPhase.RUNNING -> Text(stringResource(Res.string.codeui_np_creating), style = BrainType.body, color = c.t2)
        NewProjectPhase.APPROVAL -> {
            val card = np.approval
            Text(stringResource(Res.string.codeui_np_approval_title), style = BrainType.cardTitle, color = c.amber)
            card?.text?.takeIf { it.isNotBlank() }?.let { Text(it, style = BrainType.mono, color = c.t1) }
            // never an «Approve» that cannot be protected: it needs the approver rights AND a device lock to unlock with
            if (card != null && card.canApprove && card.nonce != null && controller.canApprove && card.status == "pending") Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                BrainButton(stringResource(Res.string.codeui_approve), onClick = { controller.decideNewProjectApproval(true) }, enabled = !np.deciding, height = 40.dp, modifier = Modifier.weight(1f))
                TextButton(onClick = { controller.decideNewProjectApproval(false) }, enabled = !np.deciding) { Text(stringResource(Res.string.codeui_deny), color = c.t1) }
            } else Text(stringResource(Res.string.codeui_np_approval_waiting), style = BrainType.bodySmall, color = c.t2)
            np.error?.let { Text(it, style = BrainType.bodySmall, color = c.rose) }
        }
        NewProjectPhase.ERROR -> {
            Text(if (np.error == "denied") stringResource(Res.string.codeui_np_denied) else np.error ?: stringResource(Res.string.codeui_np_error), style = BrainType.bodySmall, color = c.rose)
            BrainButton(stringResource(Res.string.codeui_np_retry), onClick = controller::submitNewProject, height = 50.dp, modifier = Modifier.fillMaxWidth())
        }
        NewProjectPhase.DONE -> {
            val r = np.result
            Text(stringResource(Res.string.codeui_np_success), style = BrainType.cardTitle, color = c.t1)
            r?.repo?.url?.let { Text(it, style = BrainType.mono, color = c.t2) }
            (r?.folderPath ?: r?.folder)?.let { Text(it, style = BrainType.mono, color = c.t2) }
            if (r?.sessionId != null) BrainButton(stringResource(Res.string.codeui_np_open_session_button), onClick = controller::openCreatedSession, height = 50.dp, modifier = Modifier.fillMaxWidth())
            BrainButton(stringResource(Res.string.codeui_np_close), onClick = controller::closeNewProject, filled = r?.sessionId == null, height = 50.dp, modifier = Modifier.fillMaxWidth())
        }
    }
}

@Composable
private fun Field(value: String, label: StringResource, enabled: Boolean, hint: String? = null, singleLine: Boolean = true, onChange: (String) -> Unit) {
    OutlinedTextField(
        value, onChange, singleLine = singleLine, minLines = if (singleLine) 1 else 2, enabled = enabled,
        label = { Text(stringResource(label)) }, placeholder = hint?.let { h -> { Text(h) } }, modifier = Modifier.fillMaxWidth(),
    )
}

@Composable
private fun Toggle(label: StringResource, checked: Boolean, enabled: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(label), style = BrainType.body, color = BrainTheme.colors.t1, modifier = Modifier.weight(1f))
        Switch(checked = checked, onCheckedChange = onChange, enabled = enabled)
    }
}
