package io.github.enricof64.eri.chatui.code

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chatui.composer.Chip
import io.github.enricof64.eri.chatui.panel.PanelMarker
import io.github.enricof64.eri.chatui.panel.PanelPageHeader
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.CodeProject
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * «New session» (SPEC §28.5): the folders of the server, ONE list; a project of a work space carries the quiet «Work» marker. A tap starts an EMPTY
 * session (the branch is prepared, nothing runs) and opens it: the first message written there is the task. Above the list, «Clone from
 * GitHub / Forgejo» (a fresh clone, SPEC §28) and «New project» (SPEC §112, [CodeNewProjectPage]). The plan and auto modes are changed
 * inside the session (SPEC 466); the forge remotes of a local repository and the local forks stay on Android and the web.
 */
@Composable
internal fun CodeNewPage(controller: CodeController, f: NewCode) {
    val c = BrainTheme.colors
    val clone = f.clone
    if (clone != null) {
        CodeClonePage(controller, f, clone)
        return
    }
    Column(Modifier.fillMaxSize().background(c.bg)) {
        PanelPageHeader(stringResource(Res.string.codeui_new_title), controller::closeNew, subtitle = stringResource(Res.string.codeui_new_sub))
        when {
            f.loading -> Text("…", style = BrainType.body, color = c.t3, modifier = Modifier.padding(Space.xl))
            f.error -> Text(stringResource(Res.string.codeui_new_failed), style = BrainType.body, color = c.rose, modifier = Modifier.padding(Space.xl))
            else -> LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                f.createError?.let { e -> item("err") { Text(stringResource(Res.string.codeui_new_error, e), style = BrainType.bodySmall, color = c.rose) } }
                if (f.work) item("private") {
                    Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        Column(Modifier.weight(1f)) {
                            Text(stringResource(Res.string.codeui_new_private), style = BrainType.body, color = c.t1)
                            Text(stringResource(Res.string.codeui_new_private_hint), style = BrainType.meta, color = c.t3)
                        }
                        Switch(checked = f.private, onCheckedChange = controller::setPrivate, enabled = !f.creating)
                    }
                }
                item("clone") { ActionRow(stringResource(Res.string.codeui_new_clone_row), stringResource(Res.string.codeui_new_clone_row_sub), enabled = !f.creating) { controller.openClone() } }
                item("project") { ActionRow(stringResource(Res.string.codeui_new_project_row), stringResource(Res.string.codeui_new_project_row_sub), enabled = !f.creating, onClick = controller::openNewProject) }
                if (f.projects.isEmpty()) item("empty") { Text(stringResource(Res.string.codeui_new_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(vertical = Space.md)) }
                items(f.projects, key = { it.path }) { p -> ProjectRow(p, f) { controller.startOn(p) } }
            }
        }
    }
}

/** A quiet card with a title and a line under it: the entry to a flow («Clone», «New project»). */
@Composable
private fun ActionRow(title: String, sub: String, enabled: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(20.dp)
    Column(
        Modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape).clickable(enabled = enabled, onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text(title, style = BrainType.cardTitle, color = if (enabled) c.t1 else c.t3)
        Text(sub, style = BrainType.meta, color = c.t3)
    }
}

/** «Clone from GitHub / Forgejo»: the connection, the owner and the repository (a work project prefills them); then an empty session opens on the clone. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun CodeClonePage(controller: CodeController, f: NewCode, form: CloneForm) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize().background(c.bg)) {
        PanelPageHeader(stringResource(Res.string.codeui_clone_title), controller::closeClone, subtitle = stringResource(Res.string.codeui_new_clone_row_sub))
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            if (f.connections.isEmpty()) Text(stringResource(Res.string.codeui_clone_no_connection), style = BrainType.body, color = c.amber)
            if (f.clonable.isNotEmpty()) {
                Text(stringResource(Res.string.codeui_clone_pick_work), style = BrainType.label, color = c.t2)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    f.clonable.forEach { p ->
                        val label = p.name.ifBlank { p.id }
                        Chip(label, selected = form.workProject == p.id, onClick = { val (o, r) = CodeRules.ownerRepoOf(p.primary); controller.editClone { it.copy(workProject = p.id, owner = o, repo = r) } }, description = label, enabled = !f.creating)
                    }
                }
            }
            if (f.connections.isNotEmpty()) {
                Text(stringResource(Res.string.codeui_clone_connection), style = BrainType.label, color = c.t2)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    f.connections.forEach { k ->
                        val label = listOfNotNull(k.label.ifBlank { k.provider }, k.login).joinToString(" · ")
                        Chip(label, selected = form.connection == k.id, onClick = { controller.editClone { it.copy(connection = k.id) } }, description = label, enabled = !f.creating)
                    }
                }
            }
            OutlinedTextField(form.owner, { v -> controller.editClone { it.copy(owner = v.trim()) } }, singleLine = true, enabled = !f.creating,
                label = { Text(stringResource(Res.string.codeui_clone_owner)) }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(form.repo, { v -> controller.editClone { it.copy(repo = v.trim()) } }, singleLine = true, enabled = !f.creating,
                label = { Text(stringResource(Res.string.codeui_clone_repo)) }, modifier = Modifier.fillMaxWidth())
            f.createError?.let { e -> Text(stringResource(Res.string.codeui_new_error, e), style = BrainType.bodySmall, color = c.rose) }
            BrainButton(
                stringResource(if (f.creating) Res.string.codeui_clone_cloning else Res.string.codeui_clone_start),
                onClick = controller::startClone, enabled = f.canClone, height = 50.dp, modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

@Composable
private fun ProjectRow(p: CodeProject, f: NewCode, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(20.dp)
    val ok = CodeRules.canStart(p, f.work) && !f.creating
    Column(
        Modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape).clickable(enabled = ok, onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(CodeRules.folderName(p), style = BrainType.cardTitle, color = if (ok) c.t1 else c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            if (p.projectId != null) PanelMarker(stringResource(Res.string.codeui_work))
        }
        val note = when {
            !CodeRules.canStart(p, f.work) -> stringResource(Res.string.codeui_new_needs_git)
            !p.git -> stringResource(Res.string.codeui_new_direct)
            else -> listOfNotNull(p.branch, if (p.dirty == true) "●" else null).joinToString(" ")
        }
        if (note.isNotBlank()) Text(note, style = BrainType.mono.copy(fontSize = 11.5.sp), color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}
