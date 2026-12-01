// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.history.NewProjectFormError
import io.github.enricof64.eri.shared.history.NewProjectFormLogic
import io.github.enricof64.eri.shared.history.NewProjectKind
import io.github.enricof64.eri.shared.history.NewProjectPhase
import io.github.enricof64.eri.shared.history.NewProjectUi
import io.github.enricof64.eri.ui.theme.Space as Gap
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

/** The plain project (null, as before) or one with its code (SPEC §112). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun NewProjectKindChips(kind: NewProjectKind?, onPick: (NewProjectKind?) -> Unit) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(Gap.xs)) {
        (listOf<NewProjectKind?>(null) + NewProjectKind.entries).forEach { k ->
            FilterChip(selected = kind == k, onClick = { onPick(k) }, label = { Text(stringResource(kindLabel(k))) })
        }
    }
}

private fun kindLabel(k: NewProjectKind?): StringResource = when (k) {
    null -> Res.string.work_np_plain
    NewProjectKind.SCRATCH -> Res.string.work_np_scratch
    NewProjectKind.FORK -> Res.string.work_np_fork
    NewProjectKind.LOCAL -> Res.string.work_np_local
}

private fun errorText(e: NewProjectFormError): StringResource = when (e) {
    NewProjectFormError.NAME_REQUIRED -> Res.string.work_np_err_name
    NewProjectFormError.NAME_INVALID -> Res.string.work_np_err_name_invalid
    NewProjectFormError.SOURCE_REQUIRED -> Res.string.work_np_err_source
    NewProjectFormError.CONNECTION_REQUIRED -> Res.string.work_np_err_connection
    NewProjectFormError.SESSION_NEEDS_GIT -> Res.string.work_np_err_git
}

/**
 * «Nuovo progetto» of a work space with its code (SPEC §112): the space's connections only;
 * a forge write shows its approval card here (and on the phone), then the project opens.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun WorkNewProjectDialog(np: NewProjectUi, vm: WorkViewModel, onOpen: (String) -> Unit) {
    val f = np.form
    val editable = np.phase == NewProjectPhase.FORM || np.phase == NewProjectPhase.ERROR
    AlertDialog(
        onDismissRequest = vm::closeNewProject,
        title = { Text(stringResource(Res.string.work_new_project)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(Gap.xs)) {
                    NewProjectKind.entries.forEach { k ->
                        FilterChip(selected = f.kind == k, enabled = editable, onClick = { vm.editNewProject { it.copy(kind = k) } },
                            label = { Text(stringResource(kindLabel(k))) })
                    }
                }
                if (f.kind == NewProjectKind.FORK) {
                    Field(f.sourceUrl, Res.string.work_np_source, editable) { v -> vm.editNewProject { it.copy(sourceUrl = v.trim()) } }
                }
                Field(f.name, Res.string.work_project_name, editable,
                    placeholder = if (f.kind == NewProjectKind.FORK) NewProjectFormLogic.repoNameFromUrl(f.sourceUrl) else null) { v ->
                    vm.editNewProject { it.copy(name = v.trim()) } }
                Field(f.description, Res.string.work_np_description, editable) { v -> vm.editNewProject { it.copy(description = v.take(350)) } }
                if (f.kind != NewProjectKind.LOCAL) {
                    Text(stringResource(Res.string.work_np_connection), style = MaterialTheme.typography.labelMedium,
                        modifier = Modifier.padding(top = Gap.sm))
                    if (np.connections.isEmpty()) {
                        Text(stringResource(Res.string.work_np_no_connection), style = MaterialTheme.typography.bodySmall)
                    }
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(Gap.xs)) {
                        np.connections.forEach { c ->
                            FilterChip(selected = f.connectionId == c.id, enabled = editable,
                                onClick = { vm.editNewProject { it.copy(connectionId = c.id) } },
                                label = { Text(listOfNotNull(c.label.ifBlank { c.provider }, c.login).joinToString(" · ")) })
                        }
                    }
                }
                if (f.kind == NewProjectKind.SCRATCH) {
                    Toggle(Res.string.work_np_private, f.private, editable) { v -> vm.editNewProject { it.copy(private = v) } }
                }
                if (f.kind == NewProjectKind.LOCAL) {
                    Toggle(Res.string.work_np_git_init, f.gitInit, editable) { v -> vm.editNewProject { it.copy(gitInit = v) } }
                }
                np.formError?.let { Text(stringResource(errorText(it)), color = MaterialTheme.colorScheme.error) }
                when (np.phase) {
                    NewProjectPhase.SUBMITTING, NewProjectPhase.RUNNING -> Row(verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.padding(top = Gap.sm)) {
                        CircularProgressIndicator(Modifier.padding(end = Gap.sm).size(20.dp))
                        Text(stringResource(Res.string.work_np_creating))
                    }
                    NewProjectPhase.APPROVAL -> np.approval?.let { card ->
                        Column(Modifier.padding(top = Gap.sm)) {
                            Text(card.title, style = MaterialTheme.typography.titleSmall)
                            if (card.body.isNotBlank()) Text(card.body, style = MaterialTheme.typography.bodySmall)
                            if (card.canApprove && card.nonce != null && card.status == "pending") {
                                Row {
                                    TextButton(enabled = !np.deciding, onClick = { vm.decideNewProjectApproval(true) }) {
                                        Text(stringResource(Res.string.work_np_approve)) }
                                    TextButton(enabled = !np.deciding, onClick = { vm.decideNewProjectApproval(false) }) {
                                        Text(stringResource(Res.string.work_np_deny)) }
                                }
                            } else {
                                Text(stringResource(Res.string.work_np_waiting), style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                    NewProjectPhase.ERROR -> Text(if (np.error == "denied") stringResource(Res.string.work_np_denied)
                        else np.error ?: stringResource(Res.string.work_np_failed), color = MaterialTheme.colorScheme.error)
                    NewProjectPhase.DONE -> Text(stringResource(Res.string.work_np_done), style = MaterialTheme.typography.titleSmall)
                    NewProjectPhase.FORM -> Unit
                }
            }
        },
        confirmButton = {
            when (np.phase) {
                NewProjectPhase.FORM -> TextButton(vm::submitNewProject) { Text(stringResource(Res.string.work_create)) }
                NewProjectPhase.ERROR -> TextButton(vm::submitNewProject) { Text(stringResource(Res.string.work_np_retry)) }
                NewProjectPhase.DONE -> TextButton({
                    val pid = np.result?.projectId
                    vm.closeNewProject()
                    if (pid != null) onOpen(pid)
                }) { Text(stringResource(Res.string.work_np_open)) }
                else -> Unit
            }
        },
        dismissButton = { TextButton(vm::closeNewProject) { Text(stringResource(Res.string.work_cancel)) } },
    )
}

@Composable
private fun Field(value: String, label: StringResource, enabled: Boolean, placeholder: String? = null, onChange: (String) -> Unit) {
    OutlinedTextField(value = value, onValueChange = onChange, label = { Text(stringResource(label)) }, enabled = enabled,
        singleLine = true, placeholder = placeholder?.let { p -> { Text(p) } },
        modifier = Modifier.fillMaxWidth().padding(top = Gap.xs))
}

@Composable
private fun Toggle(label: StringResource, checked: Boolean, enabled: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(vertical = Gap.xs), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween) {
        Text(stringResource(label), modifier = Modifier.weight(1f))
        Switch(checked, onChange, enabled = enabled)
    }
}
