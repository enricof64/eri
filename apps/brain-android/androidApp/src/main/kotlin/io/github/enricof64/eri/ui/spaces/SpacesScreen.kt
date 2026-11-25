package io.github.enricof64.eri.ui.spaces

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.AdminPanelSettings
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Group
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material.icons.rounded.Workspaces
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.R
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceMember
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.components.SpaceOption
import io.github.enricof64.eri.ui.components.spaceTint
import io.github.enricof64.eri.ui.sections.SectionCard
import io.github.enricof64.eri.ui.sections.SectionHeader
import io.github.enricof64.eri.ui.sections.SnackMessage
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space as Gap
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

/**
 * Sistema → «Spazi» (SPEC §56, design §7.1, §3.3): the person's spaces, a new
 * work space, and — for a work space — its name, members (role, whole space or
 * selected projects, ERI Code), projects and linked forge connections; the
 * person's own preferences (work in the morning brief, default scope of new
 * skills) and, for a server administrator, «admin can read all spaces».
 */
@Composable
fun SpacesScreen() {
    val app = LocalContext.current.container
    val vm = viewModel { SpacesViewModel(app) }
    val ui by vm.state.collectAsStateWithLifecycle()
    // Every time Spazi is shown or the app comes back: the ViewModel outlives the
    // visit (activity-scoped), and spaces may have been turned on meanwhile.
    LifecycleResumeEffect(vm) { vm.reload(); onPauseOrDispose { } }
    SnackMessage(ui.message, vm::consumeMessage)
    val open = ui.detail
    if (open != null) {
        SpaceDetail(open, ui, vm)
        return
    }
    var creating by remember { mutableStateOf(false) }
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Gap.margin, end = Gap.margin, bottom = Gap.xxl * 2),
        verticalArrangement = Arrangement.spacedBy(Gap.cardGap),
    ) {
        item { SectionHeader(stringResource(Res.string.spaces_title), stringResource(Res.string.spaces_subtitle)) }
        if (!ui.enabled) item {
            Text(stringResource(Res.string.spaces_disabled), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
        }
        item {
            SectionCard(stringResource(Res.string.spaces_mine), Icons.Rounded.Workspaces, BrainTheme.colors.lilac) {
                ui.spaces.forEach { s ->
                    Row(
                        Modifier.fillMaxWidth().clickable(enabled = s.isWork) { vm.open(s.id) }.padding(vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        DataDot(spaceTint(SpaceOption(s.id, s.name, s.isWork, s.color)), size = 10.dp)
                        Column(Modifier.weight(1f)) {
                            Text(if (s.isWork) s.name else stringResource(Res.string.space_personal), style = BrainType.body, color = BrainTheme.colors.t1)
                            Text(roleLabel(s.role), style = BrainType.meta, color = BrainTheme.colors.t3)
                        }
                    }
                }
                if (ui.enabled && ui.canCreate) {
                    Spacer(Modifier.height(8.dp))
                    BrainButton(stringResource(if (ui.spaces.any { it.isWork }) R.string.spaces_create_more else R.string.spaces_create), { creating = true },
                        filled = false, modifier = Modifier.fillMaxWidth())
                }
            }
        }
        item {
            SectionCard(stringResource(Res.string.spaces_prefs), Icons.Rounded.Tune, BrainTheme.colors.amber) {
                SwitchLine(stringResource(Res.string.spaces_work_in_brief), stringResource(Res.string.spaces_work_in_brief_hint), ui.workInBrief, enabled = ui.workInBriefKnown) {
                    vm.setWorkInBrief(it)
                }
                ui.defaultScope?.let { scope ->
                    Spacer(Modifier.height(12.dp))
                    Text(stringResource(Res.string.spaces_skill_scope), style = BrainType.body, color = BrainTheme.colors.t1)
                    Text(stringResource(Res.string.spaces_skill_scope_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
                    Spacer(Modifier.height(6.dp))
                    val scopes = listOf("personal", "work", "everywhere")
                    BrainSegmented(
                        listOf(stringResource(Res.string.spaces_scope_personal), stringResource(Res.string.spaces_scope_work), stringResource(Res.string.spaces_scope_everywhere)),
                        scopes.indexOf(scope).coerceAtLeast(0), { i -> vm.setDefaultScope(scopes[i]) },
                    )
                }
            }
        }
        ui.adminReadAll?.let { on ->
            item {
                SectionCard(stringResource(Res.string.spaces_admin), Icons.Rounded.AdminPanelSettings, BrainTheme.colors.rose) {
                    SwitchLine(stringResource(Res.string.spaces_admin_read_all), stringResource(Res.string.spaces_admin_read_all_hint), on) { vm.setAdminReadAll(it) }
                }
            }
        }
    }
    if (creating) NameDialog(stringResource(R.string.spaces_create), stringResource(Res.string.spaces_default_name), onDismiss = { creating = false }) {
        creating = false; vm.create(it)
    }
}

@Composable
private fun SpaceDetail(s: Space, ui: SpacesUi, vm: SpacesViewModel) {
    val c = BrainTheme.colors
    var renaming by remember { mutableStateOf(false) }
    var inviting by remember { mutableStateOf(false) }
    var newProject by remember { mutableStateOf(false) }
    var editing by remember { mutableStateOf<SpaceMember?>(null) }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Gap.margin), verticalArrangement = Arrangement.spacedBy(Gap.cardGap)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = vm::close) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.spaces_back), tint = c.t1) }
            Text(s.name, style = BrainType.screenTitle, color = c.t1, modifier = Modifier.weight(1f))
            if (s.canManage) TextButton(onClick = { renaming = true }) { Text(stringResource(Res.string.spaces_rename)) }
        }
        s.adminReadAll?.let { on ->
            Text(stringResource(if (on) R.string.spaces_admin_reads_yes else R.string.spaces_admin_reads_no), style = BrainType.meta, color = c.t2)
        }
        SectionCard(stringResource(Res.string.spaces_members), Icons.Rounded.Group, c.aqua) {
            ui.members.forEach { m ->
                Row(Modifier.fillMaxWidth().clickable(enabled = s.canManage) { editing = m }.padding(vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(m.displayName ?: m.userId, style = BrainType.body, color = c.t1)
                        val bits = listOfNotNull(
                            roleLabel(m.role),
                            if (m.projectScope == "selected") stringResource(Res.string.spaces_scope_selected_n, m.projects.size) else null,
                            if (m.code == true) stringResource(Res.string.spaces_code_on) else null,
                        )
                        Text(bits.joinToString(" · "), style = BrainType.meta, color = c.t3)
                    }
                }
            }
            if (s.canManage) {
                Spacer(Modifier.height(8.dp))
                BrainButton(stringResource(Res.string.spaces_invite), { inviting = true; vm.loadCandidates() }, filled = false, modifier = Modifier.fillMaxWidth())
                Text(stringResource(Res.string.spaces_guests_later), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = 6.dp))
            }
        }
        SectionCard(stringResource(Res.string.spaces_projects), Icons.Rounded.Folder, c.lilac) {
            if (ui.projects.isEmpty()) Text(stringResource(Res.string.spaces_no_projects), style = BrainType.bodySmall, color = c.t2)
            ui.projects.forEach { p ->
                Row(Modifier.fillMaxWidth().padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(p.name, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                    if (p.hasRepo) Text(stringResource(Res.string.spaces_project_repo), style = BrainType.meta, color = c.t3)
                }
            }
            if (s.canManage) {
                Spacer(Modifier.height(8.dp))
                BrainButton(stringResource(Res.string.spaces_new_project), { newProject = true }, filled = false, modifier = Modifier.fillMaxWidth())
            }
        }
        ui.connections?.let { conns ->
            SectionCard(stringResource(Res.string.spaces_connections), Icons.Rounded.Link, c.amber) {
                if (conns.isEmpty()) Text(stringResource(Res.string.spaces_no_connections), style = BrainType.bodySmall, color = c.t2)
                conns.forEach { cn ->
                    Text(listOfNotNull(cn.provider.replaceFirstChar(Char::titlecase), cn.label.ifBlank { null }, cn.login).joinToString(" · "),
                        style = BrainType.body, color = c.t1, modifier = Modifier.padding(vertical = 4.dp))
                }
                Text(stringResource(Res.string.spaces_connections_web), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = 6.dp))
            }
        }
        Spacer(Modifier.height(Gap.xxl))
    }
    if (renaming) NameDialog(stringResource(Res.string.spaces_rename), s.name, onDismiss = { renaming = false }) { renaming = false; vm.rename(s.id, it) }
    if (newProject) NameDialog(stringResource(Res.string.spaces_new_project), "", onDismiss = { newProject = false }) { newProject = false; vm.createProject(s.id, it) }
    if (inviting) MemberDialog(null, ui, s, onDismiss = { inviting = false }) { uid, role, scope, projects, code ->
        inviting = false; vm.addMember(s.id, uid, role, scope, projects, code)
    }
    editing?.let { m ->
        MemberDialog(m, ui, s, onDismiss = { editing = null }, onRemove = { editing = null; vm.removeMember(s.id, m.userId) }) { _, role, scope, projects, code ->
            editing = null; vm.updateMember(s.id, m.userId, role, scope, projects, code)
        }
    }
}

/** Invite (member == null) or edit a member: role, whole space or some projects, ERI Code. */
@Composable
private fun MemberDialog(
    member: SpaceMember?,
    ui: SpacesUi,
    space: Space,
    onDismiss: () -> Unit,
    onRemove: (() -> Unit)? = null,
    onSave: (userId: String, role: String, scope: String, projects: List<String>, code: Boolean) -> Unit,
) {
    val c = BrainTheme.colors
    var userId by remember { mutableStateOf(member?.userId ?: "") }
    var role by remember { mutableStateOf(member?.role ?: "member") }
    var scope by remember { mutableStateOf(member?.projectScope ?: "all") }
    var projects by remember { mutableStateOf(member?.projects?.keys?.toSet() ?: emptySet()) }
    var code by remember { mutableStateOf(member?.code == true) }
    var pickOpen by remember { mutableStateOf(false) }
    val roles = buildList { if (space.role == "owner") add("owner"); add("admin"); add("member") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(member?.displayName ?: stringResource(Res.string.spaces_invite)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (member == null) {
                    val picked = ui.candidates.firstOrNull { it.userId == userId }
                    Row(Modifier.fillMaxWidth().clickable { pickOpen = true }.padding(vertical = 8.dp)) {
                        Text(picked?.let { it.displayName ?: it.userId } ?: stringResource(Res.string.spaces_pick_person),
                            style = BrainType.body, color = if (picked == null) c.t3 else c.t1)
                        DropdownMenu(expanded = pickOpen, onDismissRequest = { pickOpen = false }) {
                            if (ui.candidates.isEmpty()) DropdownMenuItem(text = { Text(stringResource(Res.string.spaces_no_candidates)) }, onClick = { pickOpen = false })
                            ui.candidates.forEach { p ->
                                DropdownMenuItem(text = { Text(p.displayName ?: p.userId) }, onClick = { userId = p.userId; pickOpen = false })
                            }
                        }
                    }
                }
                Text(stringResource(Res.string.spaces_role), style = BrainType.label, color = c.t2)
                roles.forEach { r ->
                    Row(Modifier.fillMaxWidth().clickable { role = r }, verticalAlignment = Alignment.CenterVertically) {
                        RadioButton(role == r, { role = r }); Text(roleLabel(r), style = BrainType.body)
                    }
                }
                // Guests are external accounts with limits: Phase 4 (the server refuses them today)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(false, null, enabled = false); Text(stringResource(Res.string.spaces_role_guest_later), style = BrainType.body, color = c.t3)
                }
                Text(stringResource(Res.string.spaces_access), style = BrainType.label, color = c.t2)
                Row(Modifier.fillMaxWidth().clickable { scope = "all" }, verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(scope == "all", { scope = "all" }); Text(stringResource(Res.string.spaces_access_all), style = BrainType.body)
                }
                Row(Modifier.fillMaxWidth().clickable { scope = "selected" }, verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(scope == "selected", { scope = "selected" }); Text(stringResource(Res.string.spaces_access_selected), style = BrainType.body)
                }
                if (scope == "selected") ui.projects.forEach { p ->
                    Row(Modifier.fillMaxWidth().padding(start = 24.dp), verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(p.id in projects, { on -> projects = if (on) projects + p.id else projects - p.id })
                        Text(p.name, style = BrainType.body)
                    }
                }
                val codeByRole = role == "owner" || role == "admin"
                SwitchLine(stringResource(Res.string.spaces_code), stringResource(if (codeByRole) R.string.spaces_code_by_role else R.string.spaces_code_hint),
                    codeByRole || code, enabled = !codeByRole) { code = it }
                if (onRemove != null) TextButton(onClick = onRemove) { Text(stringResource(Res.string.spaces_remove_member), color = c.rose) }
            }
        },
        confirmButton = {
            TextButton(enabled = userId.isNotBlank() && (scope == "all" || projects.isNotEmpty()),
                onClick = { onSave(userId, role, scope, projects.toList(), code) }) { Text(stringResource(Res.string.spaces_save)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.spaces_cancel)) } },
    )
}

@Composable
private fun NameDialog(title: String, initial: String, onDismiss: () -> Unit, onSave: (String) -> Unit) {
    var name by remember { mutableStateOf(initial) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = { OutlinedTextField(name, { name = it.take(80) }, singleLine = true, label = { Text(stringResource(Res.string.spaces_name)) }) },
        confirmButton = { TextButton(enabled = name.isNotBlank(), onClick = { onSave(name.trim()) }) { Text(stringResource(Res.string.spaces_save)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.spaces_cancel)) } },
    )
}

@Composable
private fun SwitchLine(title: String, hint: String, checked: Boolean, enabled: Boolean = true, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f).padding(end = 12.dp)) {
            Text(title, style = BrainType.body, color = BrainTheme.colors.t1)
            Text(hint, style = BrainType.meta, color = BrainTheme.colors.t3)
        }
        BrainSwitch(checked, onChange, enabled = enabled)
    }
}

@Composable
private fun roleLabel(role: String?): String = stringResource(
    when (role) {
        "owner" -> R.string.spaces_role_owner
        "admin" -> R.string.spaces_role_admin
        "guest" -> R.string.spaces_role_guest
        else -> R.string.spaces_role_member
    },
)
