// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.work

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import io.github.enricof64.eri.brainshell.sections.formatDecimal
import io.github.enricof64.eri.chat.ui.deviceLanguage
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.work.ProjectHub
import io.github.enricof64.eri.shared.work.WorkRules
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.SkeletonLine
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space as Gap
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource
import org.jetbrains.compose.resources.pluralStringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

/** The scrolling column of a project tab, with the hub's loading / error state on top. */
@Composable
private fun TabColumn(hub: Part<ProjectHub>?, state: androidx.compose.foundation.lazy.LazyListState = androidx.compose.foundation.lazy.rememberLazyListState(), content: androidx.compose.foundation.lazy.LazyListScope.(ProjectHub?) -> Unit) {
    val c = BrainTheme.colors
    LazyColumn(
        Modifier.fillMaxSize(),
        state = state,
        contentPadding = PaddingValues(start = Gap.margin, end = Gap.margin, top = 4.dp, bottom = Gap.xxl),
        verticalArrangement = Arrangement.spacedBy(Gap.cardGap),
    ) {
        val h = hub?.data
        if (h == null && hub?.error != null) item {
            Text(describeWorkError(hub.error), style = BrainType.bodySmall, color = c.t2)
        }
        if (h == null && hub?.error == null) item { BrainCard { SkeletonLine(0.7f); Spacer(Modifier.height(8.dp)); SkeletonLine(0.5f) } }
        content(h)
    }
}

/** A section of the hub that failed alone (SPEC §61.3): one quiet line, the rest of the page stays. */
@Composable
private fun SectionFailed(hub: ProjectHub?, name: String) {
    if (hub?.errors?.containsKey(name) == true) {
        Text(stringResource(Res.string.work_section_failed), style = BrainType.meta, color = BrainTheme.colors.t3)
    }
}

@Composable
fun ProjectOverview(
    vm: WorkViewModel, ui: WorkUi, space: Space, pid: String, onTicket: (String) -> Unit,
    listState: androidx.compose.foundation.lazy.LazyListState = androidx.compose.foundation.lazy.rememberLazyListState(),
    sections: List<ProjectTab> = emptyList(), onSection: (ProjectTab) -> Unit = {},
) {
    val routineSavedMsg = stringResource(Res.string.work_routine_saved)
    val routineStartedMsg = stringResource(Res.string.work_routine_started)
    val routineDeletedMsg = stringResource(Res.string.work_routine_deleted)
    val budgetResumedMsg = stringResource(Res.string.work_budget_resumed)
    val budgetSavedMsg = stringResource(Res.string.work_budget_saved)
    val c = BrainTheme.colors
    val host = LocalWorkHost.current
    val hub = ui.hubs[pid]
    LaunchedEffect(pid) {
        vm.loadStatus(pid)
        vm.loadActivity(pid)
        vm.loadGoals(pid)
        vm.loadRoutines(pid)
        vm.loadBudget(pid)
    }
    TabColumn(hub, listState) { h ->
        if (h == null) return@TabColumn
        val t = h.sections.tickets
        val prs = (ui.code[pid] ?: h.sections.code)?.forge?.pulls?.size
        val members = ui.members.count { m -> m.projectScope == "all" || pid in m.projects.keys }
        // the home: every section the project offers, as a big card with its figure (one tap)
        if (sections.isNotEmpty()) item {
            val chats = h.sections.chats?.conversations?.size
            ProjectSectionGrid(sections, onOpen = onSection, figure = { sec ->
                when (sec) {
                    ProjectTab.TICKET -> t?.open?.toString()
                    ProjectTab.CODICE -> prs?.toString()
                    ProjectTab.CHAT -> chats?.toString()
                    ProjectTab.MEMBRI -> members.toString()
                    else -> null
                }
            })
        }
        // the person's own tasks filed under this project (personal even here), with a quick add: base projects have only these
        item("tasks") {
            val scope = androidx.compose.runtime.rememberCoroutineScope()
            val model = remember(pid) { io.github.enricof64.eri.tasks.ui.ProjectTasks(vm.projectTasks, pid, scope) }
            BrainCard { io.github.enricof64.eri.tasks.screens.ProjectTasksSection(model) }
        }
        // SPEC §105: the status written by ERI (no card at all when the request failed: degrade silently)
        val statusPart = ui.status[pid]
        if (statusPart != null && !(statusPart.data == null && statusPart.error != null)) item {
            LabeledCard(stringResource(Res.string.work_project_status)) {
                val st = statusPart.data
                val text = st?.text
                when {
                    text != null -> {
                        Text(text, style = BrainType.body, color = c.t1)
                        Spacer(Modifier.height(8.dp))
                        Text(stringResource(Res.string.work_status_written_by, st.generatedAt?.let { relative(it) } ?: "", assistantLabel()),
                            style = BrainType.meta, color = c.t3)
                    }
                    st?.refreshing == true || statusPart.loading -> Text(stringResource(Res.string.work_status_updating, assistantLabel()), style = BrainType.bodySmall, color = c.t2)
                    else -> Text(stringResource(Res.string.work_status_no_text), style = BrainType.bodySmall, color = c.t2)
                }
                Spacer(Modifier.height(8.dp))
                BrainButton(stringResource(Res.string.work_status_refresh), { vm.refreshStatus(pid) }, filled = false, height = 32.dp, enabled = !statusPart.loading)
            }
        }
        // SPEC §106: Goals, Routines, and Budget sections here
        val goalsPart = ui.goals[pid]
        if (goalsPart != null && !(goalsPart.data == null && goalsPart.error != null)) item {
            LabeledCard(stringResource(Res.string.work_goals_title)) {
                val gl = goalsPart.data
                when {
                    gl == null -> Text(stringResource(Res.string.work_loading), style = BrainType.bodySmall, color = c.t2)
                    gl.goals.isEmpty() -> Text(stringResource(Res.string.work_goal_no_goals), style = BrainType.bodySmall, color = c.t2)
                    else -> {
                        gl.goals.forEach { goal ->
                            key(goal.id) {
                                var showDialog by remember { mutableStateOf(false) }
                                Column(Modifier.clickable(enabled = gl.canEdit) { showDialog = true }.padding(vertical = 6.dp)) {
                                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                                        Column(Modifier.weight(1f)) {
                                            Text(goal.title, style = BrainType.body, color = c.t1)
                                            Text(io.github.enricof64.eri.shared.work.WorkProjectRules.goalLabel(goal), style = BrainType.meta, color = c.t3)
                                            goal.targetDate?.let { d ->
                                                Text(d, style = BrainType.bodySmall, color = c.t3)
                                            }
                                        }
                                        MiniChip(when(goal.status) { "active" -> stringResource(Res.string.work_goal_active); "done" -> stringResource(Res.string.work_goal_done); else -> stringResource(Res.string.work_goal_dropped) },
                                            if (goal.status == "done") c.aqua else if (goal.status == "dropped") c.t3 else c.amber)
                                    }
                                    androidx.compose.material3.LinearProgressIndicator(
                                        progress = { io.github.enricof64.eri.shared.work.WorkProjectRules.goalFraction(goal) },
                                        modifier = Modifier.fillMaxWidth().height(4.dp).clip(RoundedCornerShape(Radii.bar)),
                                        trackColor = c.s2,
                                    )
                                }
                                if (showDialog && gl.canEdit) {
                                    GoalDialog(goal, vm, pid, { showDialog = false }, gl.canDelete)
                                }
                            }
                        }
                        val nonDroppedCount = gl.goals.count { it.status != "dropped" }
                        if (nonDroppedCount < gl.maxGoals && gl.canEdit) {
                            Spacer(Modifier.height(8.dp))
                            var creatingGoal by remember { mutableStateOf(false) }
                            BrainButton(stringResource(Res.string.work_goal_new), { creatingGoal = true }, filled = false, height = 32.dp)
                            if (creatingGoal) {
                                NewGoalDialog(vm, pid, { creatingGoal = false })
                            }
                        }
                    }
                }
            }
        }

        val routinesPart = ui.routines[pid]
        if (routinesPart != null && !(routinesPart.data == null && routinesPart.error != null)) item {
            LabeledCard(stringResource(Res.string.work_routines_title)) {
                val rl = routinesPart.data
                when {
                    rl == null -> Text(stringResource(Res.string.work_loading), style = BrainType.bodySmall, color = c.t2)
                    rl.routines.isEmpty() -> {
                        Text(stringResource(Res.string.work_routine_no_routines), style = BrainType.bodySmall, color = c.t2)
                        if (rl.canEdit) {
                            Spacer(Modifier.height(8.dp))
                            var creatingRoutine by remember { mutableStateOf(false) }
                            BrainButton(stringResource(Res.string.work_routine_new), { creatingRoutine = true }, filled = false, height = 32.dp)
                            if (creatingRoutine) {
                                NewRoutineDialog(vm, pid, ui.goals[pid]?.data?.goals ?: emptyList(), { creatingRoutine = false })
                            }
                        }
                    }
                    else -> {
                        rl.routines.forEach { routine ->
                            key(routine.id) {
                                var showDelete by remember { mutableStateOf(false) }
                                Column(Modifier.fillMaxWidth().padding(vertical = 8.dp)) {
                                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                                        Column(Modifier.weight(1f)) {
                                            Text(routine.name, style = BrainType.body, color = c.t1)
                                            Text(io.github.enricof64.eri.shared.work.WorkProjectRules.scheduleLine(routine.schedule), style = BrainType.meta, color = c.t3)
                                            routine.nextRun?.let { nr ->
                                                Text(stringResource(Res.string.work_routine_next_run) + ": " + relative(nr), style = BrainType.bodySmall, color = c.t3)
                                            }
                                            if (routine.lastStatus != null) {
                                                Text(stringResource(Res.string.work_routine_last_status) + ": " + routine.lastStatus + (routine.lastTicket?.let { " · $it" } ?: ""), style = BrainType.bodySmall, color = c.t3)
                                            }
                                        }
                                        androidx.compose.material3.Switch(
                                            checked = routine.enabled,
                                            onCheckedChange = { vm.toggleRoutine(pid, routine.id, !routine.enabled, routineSavedMsg) },
                                            enabled = rl.canEdit
                                        )
                                    }
                                    if (rl.canEdit) {
                                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                            TextButton(onClick = { vm.runRoutineNow(pid, routine.id, routineStartedMsg) }, modifier = Modifier.weight(1f)) {
                                                Text(stringResource(Res.string.work_routine_run_now))
                                            }
                                            TextButton(onClick = { showDelete = true }, modifier = Modifier.weight(1f)) {
                                                Text(stringResource(Res.string.work_routine_delete), color = c.rose)
                                            }
                                        }
                                    }
                                }
                                if (showDelete) {
                                    AlertDialog(
                                        onDismissRequest = { showDelete = false },
                                        title = { Text(stringResource(Res.string.work_routine_delete)) },
                                        text = { Text(routine.name) },
                                        confirmButton = {
                                            TextButton(onClick = { vm.deleteRoutine(pid, routine.id, routineDeletedMsg); showDelete = false }) {
                                                Text(stringResource(Res.string.work_routine_delete), color = c.rose)
                                            }
                                        },
                                        dismissButton = {
                                            TextButton(onClick = { showDelete = false }) { Text(stringResource(Res.string.work_cancel)) }
                                        }
                                    )
                                }
                            }
                        }
                        if (rl.canEdit) {
                            Spacer(Modifier.height(8.dp))
                            var creatingRoutine by remember { mutableStateOf(false) }
                            BrainButton(stringResource(Res.string.work_routine_new), { creatingRoutine = true }, filled = false, height = 32.dp)
                            if (creatingRoutine) {
                                NewRoutineDialog(vm, pid, ui.goals[pid]?.data?.goals ?: emptyList(), { creatingRoutine = false })
                            }
                        }
                    }
                }
            }
        }

        val budgetPart = ui.budget[pid]
        if (budgetPart != null && !(budgetPart.data == null && budgetPart.error != null)) item {
            LabeledCard(stringResource(Res.string.work_budget_title)) {
                val bv = budgetPart.data
                when {
                    bv == null -> Text(stringResource(Res.string.work_loading), style = BrainType.bodySmall, color = c.t2)
                    else -> {
                        if (bv.usage.tokens > 0) {
                            Text("${io.github.enricof64.eri.shared.work.WorkProjectRules.formatTokens(bv.usage.tokens.toLong())}" + (if (bv.usage.amount > 0) " · ${formatDecimal(bv.usage.amount, 2, false)} ${bv.usage.currency}" else ""),
                                style = BrainType.body, color = c.t1)
                            Spacer(Modifier.height(8.dp))
                            bv.byModel.forEach { model ->
                                Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                                    Text(model.model, style = BrainType.meta, color = c.t2)
                                    Text(io.github.enricof64.eri.shared.work.WorkProjectRules.formatTokens(model.tokens.toLong()) + (if (model.amount > 0) " · ${formatDecimal(model.amount, 2, false)}" else ""), style = BrainType.meta, color = c.t3)
                                }
                            }
                            val frac = io.github.enricof64.eri.shared.work.WorkProjectRules.budgetFraction(bv)
                            if (frac != null) {
                                Spacer(Modifier.height(8.dp))
                                androidx.compose.material3.LinearProgressIndicator(
                                    progress = { frac },
                                    modifier = Modifier.fillMaxWidth().height(4.dp).clip(RoundedCornerShape(Radii.bar)),
                                    trackColor = c.s2,
                                )
                                Text(
                                    "${io.github.enricof64.eri.shared.work.WorkProjectRules.formatTokens(bv.usage.tokens.toLong())} / ${io.github.enricof64.eri.shared.work.WorkProjectRules.formatTokens(bv.limits.monthlyTokens?.toLong() ?: 0)}" +
                                    (if (bv.limits.monthlyAmount ?: 0.0 > 0) " · ${formatDecimal(bv.usage.amount, 2, false)} / ${formatDecimal(bv.limits.monthlyAmount ?: 0.0, 2, false)}" else ""),
                                    style = BrainType.meta, color = c.t3, modifier = Modifier.padding(vertical = 4.dp)
                                )
                            }
                        } else {
                            Text(stringResource(Res.string.work_budget_no_usage), style = BrainType.bodySmall, color = c.t2)
                        }
                        Spacer(Modifier.height(8.dp))
                        Text(stringResource(when(bv.state) { "alert" -> Res.string.work_budget_alert; "over" -> Res.string.work_budget_over; "paused" -> Res.string.work_budget_paused; else -> Res.string.work_budget_ok }),
                            style = BrainType.meta, color = when(bv.state) { "alert" -> c.amber; "over", "paused" -> c.rose; else -> c.aqua })
                        Text(stringResource(Res.string.work_budget_attribution_note), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(vertical = 4.dp))
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            if (bv.state == "paused" && bv.canManage) {
                                TextButton(onClick = { vm.overrideBudget(pid, budgetResumedMsg) }, modifier = Modifier.weight(1f)) {
                                    Text(stringResource(Res.string.work_budget_resume))
                                }
                            }
                            if (bv.canManage) {
                                var settingBudget by remember { mutableStateOf(false) }
                                TextButton(onClick = { settingBudget = true }, modifier = Modifier.weight(1f)) {
                                    Text(stringResource(Res.string.work_budget_limits))
                                }
                                if (settingBudget) {
                                    BudgetLimitsDialog(bv, vm, pid, { settingBudget = false })
                                }
                            }
                        }
                    }
                }
            }
        }

        item {
            LabeledCard(stringResource(Res.string.work_status)) {
                h.project.description?.takeIf { it.isNotBlank() }?.let { Text(it, style = BrainType.body, color = c.t1) }
                Spacer(Modifier.height(8.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    MiniChip(pluralStringResource(Res.plurals.work_open_tickets, t?.open ?: 0, t?.open ?: 0), c.amber)
                    if (prs != null) MiniChip(pluralStringResource(Res.plurals.work_prs, prs, prs), c.lilac)
                    if (members > 0) MiniChip(pluralStringResource(Res.plurals.work_members, members, members))
                }
                // Ticket status categories
                val categories = t?.byCategory.orEmpty()
                if (categories.isNotEmpty()) {
                    Spacer(Modifier.height(8.dp))
                    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        categories.forEach { (cat, count) ->
                            val catLabel = when (cat) {
                                "unstarted" -> stringResource(Res.string.work_cat_unstarted)
                                "started" -> stringResource(Res.string.work_cat_started)
                                "review" -> stringResource(Res.string.work_cat_review)
                                "backlog" -> stringResource(Res.string.work_cat_backlog)
                                else -> cat
                            }
                            Text("$catLabel · $count", style = BrainType.meta, color = c.t3)
                        }
                    }
                }
                SectionFailed(h, "tickets")
            }
        }
        // Repository card
        val code = ui.code[pid] ?: h.sections.code
        val (primary, _) = WorkRules.repos(h.project.links)
        if (primary != null) item {
            LabeledCard(stringResource(Res.string.work_repository)) {
                val repo = code?.forge?.repo
                Text(repoShort(primary.ref), style = BrainType.body, color = c.t1)
                repo?.defaultBranch?.let { br ->
                    Text(stringResource(Res.string.work_default_branch, br), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(vertical = 4.dp))
                }
                repo?.parent?.fullName?.let { up ->
                    val u = io.github.enricof64.eri.shared.work.WorkProjectRules.upstreamLine(code?.forge?.upstream)
                    val counts = listOfNotNull(
                        u?.ahead?.let { stringResource(Res.string.work_commits_ahead, it) },
                        u?.behind?.let { stringResource(Res.string.work_commits_behind, it) },
                    ).joinToString(" · ")
                    LinkRow(stringResource(Res.string.work_fork_of, up), counts, c.lilac) { host.openWeb(repo.parent?.url) }
                }
                val ci = WorkRules.ciState(code?.forge)
                if (ci != null) {
                    Text(
                        when (ci) {
                            "ok" -> stringResource(Res.string.work_ci_green)
                            "failed" -> stringResource(Res.string.work_ci_red)
                            "running" -> stringResource(Res.string.work_ci_running)
                            else -> ""
                        },
                        style = BrainType.meta, color = when (ci) { "ok" -> c.aqua; "failed" -> c.rose; else -> c.amber },
                        modifier = Modifier.padding(vertical = 4.dp)
                    )
                }
                Spacer(Modifier.height(6.dp))
                val commits = code?.forge?.commits.orEmpty().take(3)
                if (commits.isNotEmpty()) {
                    Text(stringResource(Res.string.work_last_commits), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(vertical = 4.dp))
                    commits.forEach { cm ->
                        LinkRow(cm.short.ifBlank { cm.sha.take(7) }, cm.message.take(40) + (if (cm.message.length > 40) "…" else ""), c.t3) { host.openWeb(cm.url) }
                    }
                }
            }
        }

        // Open PRs card
        val pulls = io.github.enricof64.eri.shared.work.WorkProjectRules.prRows(code)
        if (pulls.isNotEmpty()) item {
            LabeledCard(stringResource(Res.string.work_open_prs)) {
                pulls.take(3).forEach { pr ->
                    LinkRow(
                        "#${pr.number} ${pr.title}",
                        listOfNotNull(
                            pr.head,
                            when (pr.ci) {
                                "success" -> stringResource(Res.string.work_ci_green)
                                "failure" -> stringResource(Res.string.work_ci_red)
                                "pending" -> stringResource(Res.string.work_ci_running)
                                else -> null
                            }
                        ).joinToString(" · "),
                        when (pr.ci) {
                            "success" -> c.aqua
                            "failure" -> c.rose
                            "pending" -> c.amber
                            else -> c.t3
                        }
                    ) { host.openWeb(pr.url) }
                }
            }
        }

        // Recent ERI Code sessions
        if (code?.eriCode == true) item {
            LabeledCard(stringResource(Res.string.work_eri_code_sessions)) {
                val sessions = code.sessions.take(3)
                if (sessions.isEmpty()) {
                    Text(stringResource(Res.string.work_code_no_sessions), style = BrainType.meta, color = c.t3)
                } else {
                    sessions.forEach { s ->
                        val id = WorkRules.str(s, "id")
                        LinkRow(
                            WorkRules.str(s, "title") ?: WorkRules.str(s, "path") ?: (id ?: ""),
                            listOfNotNull(WorkRules.str(s, "visibility")?.let { if (it == "private") stringResource(Res.string.work_private) else stringResource(Res.string.work_shared) }).joinToString(" · "),
                            c.lilac,
                        ) { host.openCode(space.id, pid, id) }
                    }
                }
            }
        }

        // Linked folders
        val folders = io.github.enricof64.eri.shared.work.WorkProjectRules.folderRows(h.project.links, emptyList())
        val folderItems = folders.filter { it.kind in listOf("nextcloud_folder", "note_folder") }
        item {
            LabeledCard(stringResource(Res.string.work_linked_folders)) {
                if (folderItems.isEmpty()) {
                    Text(stringResource(Res.string.work_no_linked_folders), style = BrainType.meta, color = c.t3)
                } else {
                    folderItems.forEach { f ->
                        Text(f.ref, style = BrainType.bodySmall, color = c.t1, modifier = Modifier.padding(vertical = 4.dp))
                    }
                }
            }
        }

        // Architecture summary
        val arch = h.sections.architecture
        if (arch != null && arch.available) item {
            val stats = io.github.enricof64.eri.shared.work.WorkProjectRules.archStats(arch)
            LabeledCard(stringResource(Res.string.work_architecture_summary)) {
                stats?.let { (nodes, edges) ->
                    Text(
                        stringResource(Res.string.work_arch_components, nodes, edges) +
                            (arch.generatedAt?.let { " · " + relative(it) } ?: ""),
                        style = BrainType.meta, color = c.t3
                    )
                }
            }
        }

        val mine = t?.assignedToMe.orEmpty()
        if (mine.isNotEmpty()) item {
            LabeledCard(stringResource(Res.string.work_assigned_to_me)) {
                mine.forEach { tk -> TicketRow(tk, "${tk.key} · ${statusName(tk.status, tk.statusCategory)}") { onTicket(tk.id.ifBlank { tk.key }) } }
            }
        }
        item {
            LabeledCard(stringResource(Res.string.work_decisions)) {
                val d = h.sections.decisions?.items.orEmpty()
                if (d.isEmpty()) Text(stringResource(Res.string.work_decisions_none), style = BrainType.bodySmall, color = c.t2)
                d.forEach { doc ->
                    Row(Modifier.padding(vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text(doc.key.orEmpty(), style = BrainType.mono, color = c.t3)
                        Text(doc.title, style = BrainType.bodySmall, color = c.t1)
                    }
                }
                SectionFailed(h, "decisions")
            }
        }
        // SPEC §105: Project activity timeline (merged activity from API)
        item {
            LabeledCard(stringResource(Res.string.work_activity)) {
                val activityPart = ui.activity[pid]
                val items = activityPart?.data?.items.orEmpty()
                val next = activityPart?.data?.next

                if (activityPart?.data == null) {
                    // the merged timeline is not there (yet, or it failed): the hub's ticket events
                    val ev = h.sections.activity?.events.orEmpty().take(8)
                    if (ev.isEmpty()) Text(stringResource(Res.string.work_activity_none), style = BrainType.bodySmall, color = c.t2)
                    ev.forEach { e ->
                        Text(
                            listOfNotNull(e.actor, eventVerb(e.kind), e.key).joinToString(" ") + (e.at?.let { " · " + relative(it) } ?: ""),
                            style = BrainType.bodySmall, color = c.t1, modifier = Modifier.padding(vertical = 4.dp),
                        )
                    }
                    SectionFailed(h, "activity")
                } else if (items.isEmpty()) {
                    Text(stringResource(Res.string.work_activity_none), style = BrainType.bodySmall, color = c.t2)
                } else {
                    var displayCount by remember { mutableStateOf(10) }
                    items.take(displayCount).forEach { item ->
                        val groupKind = io.github.enricof64.eri.shared.work.WorkProjectRules.activityGroup(item.kind)
                        val dotColor = when (groupKind) {
                            "ticket" -> c.amber
                            "commit" -> c.aqua
                            "pr" -> c.lilac
                            "ci" -> if (item.title?.contains("failure", ignoreCase = true) == true) c.rose else c.aqua
                            "code" -> c.lilac
                            "routine" -> c.lilac
                            else -> c.t3
                        }
                        val forWhom = item.forWhom
                        val actorLabel = when {
                            item.actorKind == "agent" && forWhom != null -> stringResource(Res.string.work_activity_eri_for, forWhom, assistantLabel())
                            item.actorKind == "agent" -> item.actor ?: "ERI"
                            else -> item.actor
                        }
                        LinkRow(
                            title = item.title ?: groupKind,
                            meta = listOfNotNull(actorLabel, item.at?.let { relative(it) }).joinToString(" · "),
                            dot = dotColor
                        ) { host.openWeb(item.url) }
                    }

                    if (displayCount < items.size || next != null) {
                        Spacer(Modifier.height(8.dp))
                        if (displayCount < items.size) {
                            androidx.compose.material3.TextButton(onClick = { displayCount += 10 }) {
                                Text(stringResource(Res.string.work_activity_show_more))
                            }
                        } else if (next != null) {
                            androidx.compose.material3.TextButton(onClick = { vm.loadActivity(pid, more = true) }) {
                                Text(stringResource(Res.string.work_activity_show_more))
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun GoalDialog(goal: io.github.enricof64.eri.shared.work.Goal, vm: WorkViewModel, pid: String, onDismiss: () -> Unit, canDelete: Boolean) {
    val goalSavedMsg = stringResource(Res.string.work_goal_saved)
    val goalDeletedMsg = stringResource(Res.string.work_goal_deleted)
    val goalCanceledMsg = stringResource(Res.string.work_goal_cancel)
    val goalSaveButtonMsg = stringResource(Res.string.work_goal_save)
    val goalDeleteButtonMsg = stringResource(Res.string.work_goal_delete)
    var title by remember { mutableStateOf(goal.title) }
    var description by remember { mutableStateOf(goal.description) }
    var targetDate by remember { mutableStateOf(goal.targetDate ?: "") }
    var status by remember { mutableStateOf(goal.status) }
    val c = BrainTheme.colors

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.work_goal_title)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Gap.margin), modifier = Modifier.fillMaxWidth()) {
                OutlinedTextField(value = title, onValueChange = { title = it }, label = { Text(stringResource(Res.string.work_goal_title)) }, modifier = Modifier.fillMaxWidth(), maxLines = 2)
                OutlinedTextField(value = description, onValueChange = { description = it }, label = { Text(stringResource(Res.string.work_goal_description)) }, modifier = Modifier.fillMaxWidth(), maxLines = 3)
                OutlinedTextField(value = targetDate, onValueChange = { targetDate = it }, label = { Text(stringResource(Res.string.work_goal_target_date)) }, modifier = Modifier.fillMaxWidth())
                Text(stringResource(Res.string.work_goal_status), style = BrainType.label, color = c.t2)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf("active" to stringResource(Res.string.work_goal_active), "done" to stringResource(Res.string.work_goal_done), "dropped" to stringResource(Res.string.work_goal_dropped)).forEach { (s, label) ->
                        androidx.compose.material3.FilterChip(
                            selected = status == s,
                            onClick = { status = s },
                            label = { Text(label) },
                            modifier = Modifier.weight(1f)
                        )
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = {
                val json = buildJsonObject {
                    put("title", JsonPrimitive(title))
                    put("description", JsonPrimitive(description))
                    put("target_date", targetDate.takeIf { it.isNotBlank() }?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
                    put("status", JsonPrimitive(status))
                }.toString()
                vm.updateGoal(pid, goal.id, json, goalSavedMsg)
                onDismiss()
            }) { Text(stringResource(Res.string.work_goal_save)) }
        },
        dismissButton = {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                if (canDelete) {
                    TextButton(onClick = { vm.deleteGoal(pid, goal.id, goalDeletedMsg); onDismiss() }) {
                        Text(stringResource(Res.string.work_goal_delete), color = c.rose)
                    }
                }
                TextButton(onClick = onDismiss) { Text(stringResource(Res.string.work_goal_cancel)) }
            }
        }
    )
}

@Composable
private fun NewGoalDialog(vm: WorkViewModel, pid: String, onDismiss: () -> Unit) {
    val goalSavedMsg = stringResource(Res.string.work_goal_saved)
    val goalCanceledMsg = stringResource(Res.string.work_goal_cancel)
    var title by remember { mutableStateOf("") }
    var description by remember { mutableStateOf("") }
    var targetDate by remember { mutableStateOf("") }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.work_goal_new)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Gap.margin), modifier = Modifier.fillMaxWidth()) {
                OutlinedTextField(value = title, onValueChange = { title = it }, label = { Text(stringResource(Res.string.work_goal_title)) }, modifier = Modifier.fillMaxWidth(), maxLines = 2)
                OutlinedTextField(value = description, onValueChange = { description = it }, label = { Text(stringResource(Res.string.work_goal_description)) }, modifier = Modifier.fillMaxWidth(), maxLines = 3)
                OutlinedTextField(value = targetDate, onValueChange = { targetDate = it }, label = { Text(stringResource(Res.string.work_goal_target_date)) }, modifier = Modifier.fillMaxWidth())
            }
        },
        confirmButton = {
            TextButton(onClick = {
                val draft = io.github.enricof64.eri.shared.work.GoalDraft(
                    title = title.takeIf { it.isNotBlank() },
                    description = description,
                    targetDate = targetDate.takeIf { it.isNotBlank() },
                    status = "active"
                )
                vm.createGoal(pid, draft, goalSavedMsg)
                onDismiss()
            }) { Text(stringResource(Res.string.work_goal_save)) }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text(stringResource(Res.string.work_goal_cancel)) }
        }
    )
}

@Composable
private fun NewRoutineDialog(vm: WorkViewModel, pid: String, goals: List<io.github.enricof64.eri.shared.work.Goal>, onDismiss: () -> Unit) {
    val routineSavedMsg = stringResource(Res.string.work_routine_saved)
    val routineCanceledMsg = stringResource(Res.string.work_routine_cancel)
    var name by remember { mutableStateOf("") }
    var frequencyKind by remember { mutableStateOf("daily") }
    var dailyTime by remember { mutableStateOf("09:00") }
    var weeklyDay by remember { mutableStateOf("mon") }
    var weeklyTime by remember { mutableStateOf("09:00") }
    var cronText by remember { mutableStateOf("") }
    var title by remember { mutableStateOf("") }
    var body by remember { mutableStateOf("") }
    var labels by remember { mutableStateOf("") }
    var selectedGoalId by remember { mutableStateOf("") }
    var assignee by remember { mutableStateOf("") }
    var useEri by remember { mutableStateOf(false) }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.work_routine_new)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Gap.margin), modifier = Modifier.fillMaxWidth().heightIn(max = 500.dp).verticalScroll(rememberScrollState())) {
                OutlinedTextField(value = name, onValueChange = { name = it }, label = { Text(stringResource(Res.string.work_routine_name)) }, modifier = Modifier.fillMaxWidth())
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    listOf("daily" to stringResource(Res.string.work_routine_daily), "weekly" to stringResource(Res.string.work_routine_weekly), "cron" to stringResource(Res.string.work_routine_cron)).forEach { (kind, label) ->
                        androidx.compose.material3.FilterChip(selected = frequencyKind == kind, onClick = { frequencyKind = kind }, label = {
                            Text(label)})
                    }
                }
                when (frequencyKind) {
                    "daily" -> OutlinedTextField(value = dailyTime, onValueChange = { dailyTime = it }, label = { Text("HH:MM") }, modifier = Modifier.fillMaxWidth())
                    "weekly" -> {
                        OutlinedTextField(value = weeklyDay, onValueChange = { weeklyDay = it }, label = { Text(stringResource(Res.string.work_routine_weekly)) }, modifier = Modifier.fillMaxWidth())
                        OutlinedTextField(value = weeklyTime, onValueChange = { weeklyTime = it }, label = { Text("HH:MM") }, modifier = Modifier.fillMaxWidth())
                    }
                    "cron" -> OutlinedTextField(value = cronText, onValueChange = { cronText = it }, label = { Text("Cron") }, modifier = Modifier.fillMaxWidth())
                }
                OutlinedTextField(value = title, onValueChange = { title = it }, label = { Text(stringResource(Res.string.work_routine_title_label)) }, modifier = Modifier.fillMaxWidth())
                OutlinedTextField(value = body, onValueChange = { body = it }, label = { Text(stringResource(Res.string.work_routine_body_label)) }, modifier = Modifier.fillMaxWidth(), maxLines = 3)
                OutlinedTextField(value = labels, onValueChange = { labels = it }, label = { Text(stringResource(Res.string.work_routine_labels_label)) }, modifier = Modifier.fillMaxWidth())
                if (goals.isNotEmpty()) {
                    Text(stringResource(Res.string.work_routine_goal_label), style = BrainType.label)
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState())) {
                        listOf("" to stringResource(Res.string.work_goal_no_goals)).forEach { (gid, glabel) ->
                            androidx.compose.material3.FilterChip(selected = selectedGoalId == gid, onClick = { selectedGoalId = gid }, label = { Text(glabel) })
                        }
                        goals.forEach { goal ->
                            androidx.compose.material3.FilterChip(selected = selectedGoalId == goal.id, onClick = { selectedGoalId = goal.id }, label = { Text(goal.title) })
                        }
                    }
                }
                OutlinedTextField(value = assignee, onValueChange = { assignee = it }, label = { Text(stringResource(Res.string.work_routine_assignee_label)) }, modifier = Modifier.fillMaxWidth())
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    androidx.compose.material3.Checkbox(checked = useEri, onCheckedChange = { useEri = it })
                    Text(stringResource(Res.string.work_routine_let_eri_work, assistantLabel()))
                }
            }
        },
        confirmButton = {
            TextButton(onClick = {
                val schedule = when (frequencyKind) {
                    "daily" -> io.github.enricof64.eri.shared.work.ScheduleSpecDto(kind = "daily", time = dailyTime)
                    "weekly" -> io.github.enricof64.eri.shared.work.ScheduleSpecDto(kind = "weekly", time = weeklyTime, days = listOf(weeklyDay))
                    else -> io.github.enricof64.eri.shared.work.ScheduleSpecDto(kind = "cron", cron = cronText)
                }
                val template = io.github.enricof64.eri.shared.work.RoutineTemplate(
                    title = title,
                    body = body,
                    labels = labels.split(",").map { it.trim() }.filter { it.isNotBlank() },
                    goalId = selectedGoalId.takeIf { it.isNotBlank() },
                    assignee = assignee.takeIf { it.isNotBlank() },
                    agentId = if (useEri) "eri" else null
                )
                val draft = io.github.enricof64.eri.shared.work.RoutineDraft(
                    name = name,
                    schedule = schedule,
                    template = template,
                    enabled = true
                )
                vm.createRoutine(pid, draft, routineSavedMsg)
                onDismiss()
            }) { Text(stringResource(Res.string.work_routine_save)) }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text(stringResource(Res.string.work_routine_cancel)) }
        }
    )
}

@Composable
private fun BudgetLimitsDialog(bv: io.github.enricof64.eri.shared.work.BudgetView, vm: WorkViewModel, pid: String, onDismiss: () -> Unit) {
    val budgetSavedMsg = stringResource(Res.string.work_budget_saved)
    val budgetCanceledMsg = stringResource(Res.string.work_budget_cancel)
    var monthlyTokens by remember { mutableStateOf((bv.limits.monthlyTokens ?: 0).toString()) }
    var monthlyAmount by remember { mutableStateOf((bv.limits.monthlyAmount ?: 0.0).toString()) }
    var alertPct by remember { mutableStateOf((bv.limits.alertPct).toString()) }
    var hardStop by remember { mutableStateOf(bv.limits.hardStop) }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.work_budget_limits)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Gap.margin), modifier = Modifier.fillMaxWidth()) {
                OutlinedTextField(value = monthlyTokens, onValueChange = { monthlyTokens = it }, label = { Text(stringResource(Res.string.work_budget_monthly_tokens)) }, modifier = Modifier.fillMaxWidth())
                OutlinedTextField(value = monthlyAmount, onValueChange = { monthlyAmount = it }, label = { Text(stringResource(Res.string.work_budget_monthly_amount)) }, modifier = Modifier.fillMaxWidth())
                OutlinedTextField(value = alertPct, onValueChange = { alertPct = it }, label = { Text(stringResource(Res.string.work_budget_alert_pct)) }, modifier = Modifier.fillMaxWidth())
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    androidx.compose.material3.Checkbox(checked = hardStop, onCheckedChange = { hardStop = it })
                    Text(stringResource(Res.string.work_budget_hard_stop))
                }
            }
        },
        confirmButton = {
            TextButton(onClick = {
                val draft = io.github.enricof64.eri.shared.work.BudgetLimitsDraft(
                    monthlyTokens = monthlyTokens.toIntOrNull(),
                    monthlyAmount = monthlyAmount.toDoubleOrNull(),
                    currency = bv.limits.currency.takeIf { it.isNotBlank() },
                    alertPct = alertPct.toIntOrNull(),
                    hardStop = hardStop
                )
                vm.setBudget(pid, draft, budgetSavedMsg)
                onDismiss()
            }) { Text(stringResource(Res.string.work_budget_save)) }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text(stringResource(Res.string.work_budget_cancel)) }
        }
    )
}

@Composable
private fun eventVerb(kind: String): String = stringResource(
    when (kind) {
        "created" -> Res.string.work_ev_created
        "comment" -> Res.string.work_ev_comment
        "status" -> Res.string.work_ev_status
        "link" -> Res.string.work_ev_link
        "sync_in" -> Res.string.work_ev_sync
        else -> Res.string.work_ev_changed
    },
)

/**
 * Ticket tab of a project (SPEC §778.5): «Lista» (the open tickets by column, as before) and «Bacheca» (ERI Board:
 * the editable project board). The board is the default on a wide screen, the list on a phone.
 */
@Composable
fun ProjectBoard(vm: WorkViewModel, ui: WorkUi, space: Space, pid: String, onTicket: (String) -> Unit) {
    androidx.compose.foundation.layout.BoxWithConstraints(Modifier.fillMaxSize()) {
        val wide = maxWidth >= 720.dp
        var view by androidx.compose.runtime.saveable.rememberSaveable(wide) { mutableStateOf(if (wide) 1 else 0) }
        Column(Modifier.fillMaxSize()) {
            io.github.enricof64.eri.ui.components.BrainSegmented(
                listOf(stringResource(Res.string.work_view_list), stringResource(Res.string.work_view_board)),
                view, { view = it }, Modifier.padding(horizontal = Gap.margin, vertical = 6.dp).heightIn(min = 44.dp),
            )
            if (view == 1) ProjectKanban(vm, ui, space, pid, onTicket) { ProjectList(vm, ui, space, pid, onTicket) }
            else ProjectList(vm, ui, space, pid, onTicket)
        }
    }
}

/** The editable board of one project (the shared component), with the list as the fallback of an older server. */
@Composable
private fun ProjectKanban(vm: WorkViewModel, ui: WorkUi, space: Space, pid: String, onTicket: (String) -> Unit, fallback: @Composable () -> Unit) {
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    val controller = remember(vm, pid) { io.github.enricof64.eri.kanban.BoardController(vm.boardSource(pid), scope) }
    var creating by remember { mutableStateOf(false) }
    io.github.enricof64.eri.kanban.BoardView(
        controller, onOpenCard = { onTicket(it.id) }, onNewCard = { creating = true },
        personName = { id -> ui.members.firstOrNull { it.userId == id }?.displayName ?: id },
        unavailable = fallback,
    )
    if (creating) TicketEditor(vm, ui, space, ticket = null, projectId = pid, onDismiss = { creating = false })
}

/** The project's tickets as they were: open tickets by column and «Nuovo ticket». */
@Composable
private fun ProjectList(vm: WorkViewModel, ui: WorkUi, space: Space, pid: String, onTicket: (String) -> Unit) {
    val part = ui.projectTickets[pid]
    var creating by remember { mutableStateOf(false) }
    androidx.compose.foundation.layout.Box(Modifier.fillMaxSize()) {
        Board(part?.data, part?.error, header = {}, footer = {
            if (ui.trackers[pid]?.trackers?.isNotEmpty() == true) Text(stringResource(Res.string.work_tracker_synced), style = BrainType.meta, color = BrainTheme.colors.t3)
            androidx.compose.foundation.layout.Spacer(Modifier.height(FAB_CLEARANCE))
        }, onTicket = onTicket)
        NewTicketFab(space, { creating = true }, Modifier.align(Alignment.BottomEnd).padding(end = 14.dp, bottom = 14.dp))
    }
    if (creating) TicketEditor(vm, ui, space, ticket = null, projectId = pid, onDismiss = { creating = false })
}

/** Codice (SPEC §63): repos primary/mirror, PRs, CI, ERI Code sessions, «Apri sessione». */
@Composable
fun ProjectCodeTab(vm: WorkViewModel, ui: WorkUi, space: Space, pid: String) {
    val c = BrainTheme.colors
    val host = LocalWorkHost.current
    val hub = ui.hubs[pid]
    TabColumn(hub) { h ->
        if (h == null) return@TabColumn
        val code = ui.code[pid] ?: h.sections.code
        val (primary, mirrors) = WorkRules.repos(h.project.links)
        item {
            LabeledCard(stringResource(Res.string.work_repos)) {
                if (primary == null && mirrors.isEmpty()) Text(stringResource(Res.string.work_no_repo), style = BrainType.bodySmall, color = c.t2)
                primary?.let { p ->
                    val ci = WorkRules.ciState(code?.forge)
                    LinkRow(
                        stringResource(Res.string.work_repo_primary, repoShort(p.ref)),
                        when (ci) {
                            "ok" -> stringResource(Res.string.work_ci_green)
                            "failed" -> stringResource(Res.string.work_ci_red)
                            "running" -> stringResource(Res.string.work_ci_running)
                            else -> ""
                        },
                        if (ci == "failed") c.rose else c.aqua,
                    ) { host.openWeb(code?.forge?.repo?.url ?: p.ref) }
                }
                mirrors.forEach { m -> LinkRow(stringResource(Res.string.work_repo_mirror, repoShort(m.ref)), "", c.t3) { host.openWeb(m.ref) } }
                code?.forge?.let { f ->
                    if (!f.available) Text(
                        stringResource(if (f.reason == "no_connection") Res.string.work_forge_no_connection else Res.string.work_forge_unavailable),
                        style = BrainType.meta, color = c.t3,
                    )
                    if (f.stale) Text(stringResource(Res.string.work_forge_stale), style = BrainType.meta, color = c.t3)
                }
            }
        }
        val localFolders = io.github.enricof64.eri.shared.work.WorkProjectRules.localFolders(h.project.links)
        if (localFolders.isNotEmpty()) item {
            LabeledCard(stringResource(Res.string.work_local_folder)) {
                localFolders.forEach { path ->
                    Text(path, style = BrainType.body, color = c.t1, modifier = Modifier.padding(vertical = 4.dp))
                }
            }
        }
        val pulls = io.github.enricof64.eri.shared.work.WorkProjectRules.prRows(code)
        if (pulls.isNotEmpty()) item {
            val mergeSent = stringResource(Res.string.work_merge_requested)
            LabeledCard(stringResource(Res.string.work_pulls)) {
                pulls.forEach { pr ->
                    Row(Modifier.fillMaxWidth().padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Column(Modifier.weight(1f)) {
                            Text("#${pr.number} ${pr.title}", style = BrainType.body, color = c.t1)
                            val ciColor = when (pr.ci) {
                                "success" -> c.aqua
                                "failure" -> c.rose
                                "pending" -> c.amber
                                else -> c.t3
                            }
                            val ciLabel = when (pr.ci) {
                                "success" -> stringResource(Res.string.work_ci_green)
                                "failure" -> stringResource(Res.string.work_ci_red)
                                "pending" -> stringResource(Res.string.work_ci_running)
                                else -> null
                            }
                            val meta = listOfNotNull(
                                pr.head,
                                ciLabel,
                                if (pr.draft) stringResource(Res.string.work_draft) else null,
                            ).joinToString(" · ")
                            Text(meta, style = BrainType.meta, color = ciColor)
                        }
                        pr.url?.let {
                            BrainButton(stringResource(Res.string.work_open), { host.openWeb(it) }, filled = false, height = 32.dp)
                        }
                        val session = pr.sessionId
                        if (pr.mergeReady && session != null) {
                            val enabled = session !in ui.merging
                            BrainButton(
                                stringResource(Res.string.work_merge_button),
                                { vm.merge(pid, session, mergeSent) },
                                filled = false,
                                height = 32.dp,
                                enabled = enabled,
                            )
                        }
                    }
                }
            }
        }
        val runs = code?.forge?.ci.orEmpty()
        if (runs.isNotEmpty()) item {
            LabeledCard(stringResource(Res.string.work_ci)) {
                runs.take(5).forEach { r ->
                    val col = when { r.status != null && r.status != "completed" -> c.amber; r.conclusion == "success" -> c.aqua; else -> c.rose }
                    LinkRow(r.name ?: "CI", listOfNotNull(r.branch, r.conclusion ?: r.status).joinToString(" · "), col) { host.openWeb(r.url) }
                }
            }
        }
        // Fork and upstream info
        val repo = code?.forge?.repo
        if (repo?.fork == true || repo?.parent != null) item {
            LabeledCard(stringResource(Res.string.work_repo_primary, repoShort(repo?.url ?: ""))) {
                repo?.parent?.let { p ->
                    LinkRow(
                        stringResource(Res.string.work_fork_of, p.fullName ?: ""),
                        "",
                        c.lilac,
                    ) { host.openWeb(p.url ?: "") }
                }
                val upstreamState = io.github.enricof64.eri.shared.work.WorkProjectRules.upstreamLine(code?.forge?.upstream)
                upstreamState?.let { u ->
                    val aheadBehind = listOfNotNull(
                        u.ahead?.let { stringResource(Res.string.work_commits_ahead, it) },
                        u.behind?.let { stringResource(Res.string.work_commits_behind, it) },
                    ).joinToString(" · ")
                    if (aheadBehind.isNotBlank()) {
                        Text(aheadBehind, style = BrainType.meta, color = c.t3, modifier = Modifier.padding(vertical = 4.dp))
                    }
                }
            }
        }
        // Latest commits
        val commits = code?.forge?.commits.orEmpty()
        if (commits.isNotEmpty()) item {
            LabeledCard(stringResource(Res.string.work_latest_commits)) {
                commits.take(3).forEach { cm ->
                    LinkRow(
                        cm.short.ifBlank { cm.sha.take(7) },
                        cm.message.take(60) + (if (cm.message.length > 60) "…" else ""),
                        c.t3,
                    ) { host.openWeb(cm.url) }
                    cm.author?.let { a ->
                        Text(listOfNotNull(a, cm.date?.let { relative(it) }).joinToString(" · "),
                            style = BrainType.meta, color = c.t3, modifier = Modifier.padding(vertical = 2.dp))
                    }
                }
            }
        }
        // Branches
        val branches = code?.forge?.branches.orEmpty().take(10)
        if (branches.isNotEmpty()) item {
            LabeledCard(stringResource(Res.string.work_branches)) {
                branches.forEach { b ->
                    Text(WorkRules.str(b, "name") ?: "?", style = BrainType.bodySmall, color = c.t1, modifier = Modifier.padding(vertical = 4.dp))
                }
                if (code?.forge?.branches?.size ?: 0 > 10) Text(
                    stringResource(Res.string.work_more_branches, (code?.forge?.branches?.size ?: 0) - 10),
                    style = BrainType.meta, color = c.t3
                )
            }
        }
        // Known forks
        val knownForks = code?.forge?.forks.orEmpty()
        if (knownForks.isNotEmpty()) item {
            val forkCount = code?.forge?.repo?.forksCount
            LabeledCard(stringResource(Res.string.work_known_forks, if (forkCount != null && forkCount > knownForks.size) forkCount else knownForks.size)) {
                knownForks.forEach { f ->
                    LinkRow(
                        f.fullName ?: "",
                        listOfNotNull(f.owner, f.updatedAt?.let { relative(it) }).joinToString(" · "),
                        c.t3,
                    ) { host.openWeb(f.url) }
                }
            }
        }
        item {
            LabeledCard(stringResource(Res.string.work_code_sessions)) {
                val sessions = code?.sessions.orEmpty()
                if (code?.eriCode != true) Text(stringResource(Res.string.work_code_no_permission), style = BrainType.bodySmall, color = c.t2)
                sessions.forEach { s ->
                    val id = WorkRules.str(s, "id")
                    LinkRow(
                        WorkRules.str(s, "title") ?: WorkRules.str(s, "path") ?: (id ?: ""),
                        listOfNotNull(WorkRules.str(s, "visibility")?.let { v -> if (v == "private") stringResource(Res.string.work_private) else stringResource(Res.string.work_shared) }, WorkRules.str(s, "author")).joinToString(" · "),
                        c.lilac,
                    ) { host.openCode(space.id, pid, id) }
                }
                if (code?.eriCode == true && primary != null) {
                    Spacer(Modifier.height(8.dp))
                    val missing = stringResource(Res.string.work_chat_app_missing)
                    BrainButton(stringResource(Res.string.work_code_open_session), { if (!host.openCode(space.id, pid)) vm.tell(missing) }, height = 44.dp, modifier = Modifier.fillMaxWidth())
                }
            }
        }
        // SPEC §86: the local forks of the project's repo (with the code permission)
        if (code?.eriCode == true) item { ProjectForksCard(vm, ui, pid) }
        // SPEC §87: their graph, one row per commit (read-only; tap a branch for its fork card)
        if (code?.eriCode == true && pid in ui.graphOpen) forkGraphItems(vm, ui, pid)
    }
}

/** «Fork» (SPEC §86): the project's local forks, their state, «Pulisci» for a space owner/admin. */
@Composable
private fun ProjectForksCard(vm: WorkViewModel, ui: WorkUi, pid: String) {
    val c = BrainTheme.colors
    androidx.compose.runtime.LaunchedEffect(pid) { vm.loadForks(pid) }
    var confirm by remember { mutableStateOf<Pair<String?, Int>?>(null) }
    val part = ui.forks[pid]
    val busy = pid in ui.forksBusy
    LabeledCard(stringResource(Res.string.work_forks)) {
        val d = part?.data
        when {
            d == null && part?.error != null -> Text(describeWorkError(part.error), style = BrainType.bodySmall, color = c.t2)
            d == null -> SkeletonLine(0.6f)
            !d.available -> Text(stringResource(Res.string.work_forks_no_local), style = BrainType.bodySmall, color = c.t2)
            else -> {
                val rows = io.github.enricof64.eri.shared.history.CodeForks.sorted(d.forks)
                if (rows.isEmpty()) Text(stringResource(Res.string.work_forks_none), style = BrainType.bodySmall, color = c.t2)
                else Text(stringResource(Res.string.work_forks_summary,
                    io.github.enricof64.eri.shared.history.CodeForks.count(rows, "merged"), io.github.enricof64.eri.shared.history.CodeForks.count(rows, "active"),
                    io.github.enricof64.eri.shared.history.CodeForks.count(rows, "abandoned")), style = BrainType.meta, color = c.t3)
                rows.forEach { fk -> WorkForkRow(fk, canClean = d.canClean && !busy) { confirm = fk.path to 1 } }
                if (rows.isNotEmpty()) TextButton(onClick = { vm.toggleGraph(pid) }) {
                    Text(stringResource(if (pid in ui.graphOpen) Res.string.work_graph_hide else Res.string.work_graph_show))
                }
                ui.forksDone[pid]?.let { r ->
                    Text(stringResource(Res.string.work_forks_done, r.removed.size, r.skipped.size, r.errors.size), style = BrainType.meta, color = c.t2)
                }
                val n = io.github.enricof64.eri.shared.history.CodeForks.cleanable(rows).size
                if (n > 0 && d.canClean) {
                    Spacer(Modifier.height(8.dp))
                    BrainButton(pluralStringResource(Res.plurals.work_forks_clean_all, n, n), { confirm = null to n }, height = 44.dp,
                        enabled = !busy, modifier = Modifier.fillMaxWidth())
                } else if (n > 0) Text(stringResource(Res.string.work_forks_admin_only), style = BrainType.meta, color = c.t3)
            }
        }
    }
    confirm?.let { (fork, n) ->
        AlertDialog(
            onDismissRequest = { confirm = null },
            title = { Text(stringResource(Res.string.work_forks_confirm_title)) },
            text = { Text(pluralStringResource(Res.plurals.work_forks_confirm, n, n)) },
            confirmButton = { TextButton(onClick = { confirm = null; vm.cleanForks(pid, fork) }) { Text(stringResource(Res.string.work_fork_clean_one)) } },
            dismissButton = { TextButton(onClick = { confirm = null }) { Text(stringResource(Res.string.work_cancel)) } },
        )
    }
}

/** The graph's rows as items of the tab's list: filters, then one row per commit (SPEC §87). */
private fun androidx.compose.foundation.lazy.LazyListScope.forkGraphItems(vm: WorkViewModel, ui: WorkUi, pid: String) {
    val part = ui.graphs[pid]
    item {
        val c = BrainTheme.colors
        LabeledCard(stringResource(Res.string.work_graph_title)) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                listOf("active" to Res.string.work_graph_active, "merged" to Res.string.work_graph_merged,
                    "abandoned" to Res.string.work_graph_abandoned).forEach { (st, label) ->
                    val on = st in ui.graphInclude
                    TextButton(onClick = { vm.toggleGraphState(pid, st) }) {
                        Text((if (on) "✓ " else "") + stringResource(label), color = if (on) c.t1 else c.t3, style = BrainType.meta)
                    }
                }
            }
            when {
                part?.data == null && part?.error != null -> Text(describeWorkError(part.error), style = BrainType.bodySmall, color = c.t2)
                part?.data == null -> SkeletonLine(0.5f)
                part.data.rows.isEmpty() -> Text(stringResource(Res.string.work_graph_empty), style = BrainType.bodySmall, color = c.t2)
            }
        }
    }
    val g = part?.data ?: return
    val busy = pid in ui.forksBusy
    items(g.rows.size, key = { i -> g.rows[i].sha.ifBlank { "r$i" } }) { i -> ForkGraphRowView(vm, g, g.rows[i], pid, busy) }
}

/** One graph row: the lanes on a Canvas (the server's segments), the labels and the subject. */
@Composable
private fun ForkGraphRowView(vm: WorkViewModel, g: io.github.enricof64.eri.shared.history.ForkGraph,
                             row: io.github.enricof64.eri.shared.history.ForkGraphRow, pid: String, busy: Boolean) {
    val c = BrainTheme.colors
    val palette = listOf(c.t2, c.aqua, c.lilac, c.amber, c.rose, c.t1)
    fun col(i: Int) = palette[((i % palette.size) + palette.size) % palette.size]
    val fork = g.forkOf(row)
    var open by remember { mutableStateOf(false) }
    val laneW = 14.dp
    val rowH = 30.dp
    Row(
        Modifier.fillMaxWidth().height(rowH).then(if (fork != null) Modifier.clickable { open = true } else Modifier),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        androidx.compose.foundation.Canvas(Modifier.width(laneW * maxOf(1, g.lanes)).fillMaxHeight()) {
            val lw = laneW.toPx()
            val h = size.height
            fun x(l: Int) = l * lw + lw / 2
            fun y(v: Int) = v * h / 2
            for (sg in row.segs) {
                if (sg.size < 5) continue
                val path = androidx.compose.ui.graphics.Path().apply {
                    moveTo(x(sg[0]), y(sg[1]))
                    if (sg[0] == sg[2]) lineTo(x(sg[2]), y(sg[3]))
                    else {
                        val my = (y(sg[1]) + y(sg[3])) / 2
                        cubicTo(x(sg[0]), my, x(sg[2]), my, x(sg[2]), y(sg[3]))
                    }
                }
                drawPath(path, col(sg[4]), style = androidx.compose.ui.graphics.drawscope.Stroke(width = 2.dp.toPx()))
            }
            val center = androidx.compose.ui.geometry.Offset(x(row.lane), h / 2)
            if (row.wip) drawCircle(c.amber, 4.5.dp.toPx(), center, style = androidx.compose.ui.graphics.drawscope.Stroke(width = 1.5.dp.toPx()))
            else drawCircle(col(row.colour), (if (row.labels.isNotEmpty()) 5.5 else 4.0).dp.toPx(), center)
        }
        Spacer(Modifier.width(6.dp))
        Column(Modifier.weight(1f)) {
            val labels = row.labels.joinToString("  ") { it.name }
            val text = if (row.wip) stringResource(Res.string.work_graph_wip, row.changes ?: 0) else row.subject
            Text(if (labels.isNotEmpty()) "$labels  $text" else text, style = BrainType.meta,
                color = if (row.labels.isNotEmpty()) col(row.labels.first().colour) else c.t2, maxLines = 1,
                overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
        }
    }
    if (open && fork != null) {
        AlertDialog(
            onDismissRequest = { open = false },
            title = { Text(fork.name.ifBlank { fork.path }) },
            text = { WorkForkRow(fork, canClean = false) {} },
            confirmButton = {
                if (fork.cleanable && g.canClean && !busy) TextButton(onClick = { open = false; vm.cleanForks(pid, fork.path) }) {
                    Text(stringResource(Res.string.work_fork_clean_one))
                } else TextButton(onClick = { open = false }) { Text(stringResource(Res.string.work_ok)) }
            },
            dismissButton = { if (fork.cleanable && g.canClean) TextButton(onClick = { open = false }) { Text(stringResource(Res.string.work_cancel)) } },
        )
    }
}

/** One fork: name and state, then branch · age · ↑↓ · clean/dirty · PR; «Pulisci» when it may go. */
@Composable
private fun WorkForkRow(fk: io.github.enricof64.eri.shared.history.CodeFork, canClean: Boolean, onClean: () -> Unit) {
    val c = BrainTheme.colors
    val tone = when (fk.state) { "merged" -> c.aqua; "abandoned" -> c.amber; else -> c.t3 }
    val state = stringResource(when (fk.state) {
        "merged" -> Res.string.work_fork_state_merged
        "abandoned" -> Res.string.work_fork_state_abandoned
        else -> Res.string.work_fork_state_active
    })
    val now = kotlin.time.Clock.System.now().epochSeconds
    val meta = listOfNotNull(
        fk.branch ?: fk.head?.let { "@$it" },
        io.github.enricof64.eri.shared.history.CodeForks.ageDays(fk, now)?.let { stringResource(Res.string.work_fork_days, it.toInt()) },
        io.github.enricof64.eri.shared.history.CodeForks.aheadBehind(fk),
        when (fk.dirty) { true -> stringResource(Res.string.work_fork_dirty); false -> stringResource(Res.string.work_fork_clean); else -> null },
        fk.pr?.takeIf { it.number > 0 }?.let { stringResource(Res.string.work_fork_pr, it.number, it.state) },
        if (fk.kind == "clone") stringResource(Res.string.work_fork_clone) else null,
    ).joinToString(" · ")
    Column(Modifier.fillMaxWidth().padding(vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(fk.name.ifBlank { fk.path }, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
            Text(state, style = BrainType.meta, color = tone)
        }
        Text(meta, style = BrainType.meta, color = if (fk.dirty == true) c.amber else c.t3)
        val kept = io.github.enricof64.eri.shared.history.CodeForks.keptBecause(fk)
        if (fk.state == "merged" && kept.isNotEmpty()) Text(stringResource(Res.string.work_fork_kept, kept.joinToString(", ")), style = BrainType.meta, color = c.amber)
        if (canClean && fk.cleanable) TextButton(onClick = onClean) { Text(stringResource(Res.string.work_fork_clean_one)) }
    }
}

/** Note (ERI Note folder) and Documenti (Nextcloud folder), SPEC §62: linked, never copied. */
@Composable
fun ProjectFolderTab(vm: WorkViewModel, ui: WorkUi, space: Space, pid: String, kind: String) {
    val c = BrainTheme.colors
    val host = LocalWorkHost.current
    val hub = ui.hubs[pid]
    var linking by remember { mutableStateOf(false) }
    val notConfigured = stringResource(Res.string.work_nextcloud_missing)
    TabColumn(hub) { h ->
        if (h == null) return@TabColumn
        val ref = WorkRules.folder(h.project.links, kind)
        val check = ui.folders["$pid/$kind"]
        val isNotes = kind == "note_folder"
        item {
            LabeledCard(stringResource(if (isNotes) Res.string.work_note_folder else Res.string.work_nc_folder)) {
                when {
                    check?.reason == "not_configured" -> {
                        Text(notConfigured, style = BrainType.bodySmall, color = c.t1)
                        Spacer(Modifier.height(8.dp))
                        Text(stringResource(Res.string.work_nextcloud_missing_hint), style = BrainType.meta, color = c.t3)
                    }
                    ref == null -> {
                        Text(stringResource(if (isNotes) Res.string.work_note_none else Res.string.work_nc_none), style = BrainType.bodySmall, color = c.t2)
                        Spacer(Modifier.height(8.dp))
                        BrainButton(stringResource(Res.string.work_link_folder), { linking = true }, filled = false, height = 44.dp)
                    }
                    else -> {
                        Text(ref, style = BrainType.body, color = c.t1)
                        if (isNotes) check?.notes?.let { n -> Text(pluralStringResource(Res.plurals.work_notes_count, n, n), style = BrainType.meta, color = c.t3) }
                        if (check?.ok == false) Text(stringResource(Res.string.work_folder_missing), style = BrainType.meta, color = c.rose)
                        check?.link?.let { l ->
                            Spacer(Modifier.height(8.dp))
                            BrainButton(stringResource(Res.string.work_open_web), { host.openWeb(l) }, filled = false, height = 44.dp)
                        }
                    }
                }
                Spacer(Modifier.height(8.dp))
                Text(stringResource(if (isNotes) Res.string.work_note_hint else Res.string.work_nc_hint, assistantLabel()), style = BrainType.meta, color = c.t3)
            }
        }
        if (!isNotes) {
            val docs = h.sections.docs?.items.orEmpty()
            if (docs.isNotEmpty()) item {
                LabeledCard(stringResource(Res.string.work_project_docs)) {
                    docs.forEach { d -> Text("${d.key.orEmpty()} ${d.title}", style = BrainType.bodySmall, color = c.t1, modifier = Modifier.padding(vertical = 4.dp)) }
                }
            }
        }
    }
    if (linking) {
        var path by remember { mutableStateOf(if (kind == "note_folder") "" else "/") }
        var manualMode by remember { mutableStateOf(false) }
        val browse = ui.folderBrowse["$pid/$kind"]

        var newName by remember { mutableStateOf("") }
        LaunchedEffect(path, manualMode) {
            if (!manualMode) vm.browseFolder(pid, kind, path)
        }

        AlertDialog(
            onDismissRequest = { linking = false },
            title = { Text(stringResource(Res.string.work_link_folder)) },
            text = {
                Column {
                    if (!manualMode) {
                        // Folder picker mode
                        Text(stringResource(if (kind == "note_folder") Res.string.work_folder_picker_hint else Res.string.work_folder_picker_hint), style = BrainType.meta, color = c.t3)
                        Spacer(Modifier.height(8.dp))

                        // Current path display
                        Text(path.ifBlank { "/" }, style = BrainType.body, color = c.t1, modifier = Modifier.padding(vertical = 4.dp))

                        // Parent navigation
                        val browse_data = browse?.data
                        if (browse_data?.parent != null) {
                            TextButton(onClick = { path = browse_data.parent!! }) {
                                Text(".. " + stringResource(Res.string.work_folder_up), style = BrainType.meta)
                            }
                            Spacer(Modifier.height(4.dp))
                        }

                        // Scrollable folder list
                        when {
                            browse?.loading == true -> Text(stringResource(Res.string.work_loading), style = BrainType.meta, color = c.t3)
                            browse?.error != null -> Text(browse.error?.message ?: stringResource(Res.string.work_error), style = BrainType.meta, color = c.rose)
                            browse_data?.reason == "not_configured" -> Text(notConfigured, style = BrainType.meta, color = c.t2)
                            browse_data?.ok == false -> Text(stringResource(if (browse_data.reason == "not_found") Res.string.work_folder_not_found else Res.string.work_error), style = BrainType.meta, color = c.rose)
                            else -> {
                                val folders = browse_data?.folders.orEmpty()
                                if (folders.isEmpty()) {
                                    Text(stringResource(Res.string.work_folder_empty), style = BrainType.meta, color = c.t3)
                                } else {
                                    LazyColumn(
                                        Modifier.fillMaxWidth().heightIn(max = 320.dp),
                                        verticalArrangement = Arrangement.spacedBy(4.dp)
                                    ) {
                                        items(folders.size) { i ->
                                            val f = folders[i]
                                            val subpath = f.path.takeIf { it.isNotBlank() }
                                            Row(
                                                Modifier.fillMaxWidth().clickable(enabled = subpath != null) { if (subpath != null) path = subpath }
                                                    .padding(8.dp),
                                                verticalAlignment = Alignment.CenterVertically,
                                                horizontalArrangement = Arrangement.spacedBy(8.dp)
                                            ) {
                                                Column(Modifier.weight(1f)) {
                                                    Text(f.name, style = BrainType.body, color = c.t1)
                                                    f.notes?.let { n ->
                                                        Text(pluralStringResource(Res.plurals.work_notes_count, n, n), style = BrainType.meta, color = c.t3)
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        if (kind == "note_folder" && browse_data?.ok == true) {
                            // a new ERI Note folder: the first note creates it
                            Spacer(Modifier.height(8.dp))
                            val target = io.github.enricof64.eri.shared.work.WorkProjectRules.newFolderPath(kind, path, newName)
                            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                OutlinedTextField(newName, { newName = it }, singleLine = true, modifier = Modifier.weight(1f),
                                    label = { Text(stringResource(Res.string.work_folder_new)) })
                                TextButton(enabled = target != null, onClick = {
                                    if (target != null) { linking = false; vm.linkFolder(pid, kind, target, notConfigured) }
                                }) { Text(stringResource(Res.string.work_folder_create_here)) }
                            }
                        }
                        Spacer(Modifier.height(8.dp))
                        TextButton(onClick = { manualMode = true }) {
                            Text(stringResource(Res.string.work_folder_manual))
                        }
                    } else {
                        // Manual path entry mode
                        Text(stringResource(if (kind == "note_folder") Res.string.work_link_note_hint else Res.string.work_link_nc_hint), style = BrainType.meta, color = c.t3)
                        OutlinedTextField(path, { path = it }, singleLine = true, label = { Text(stringResource(Res.string.work_folder_path)) })
                    }
                }
            },
            confirmButton = {
                val canPick = io.github.enricof64.eri.shared.work.WorkProjectRules.canPick(kind, path)
                TextButton(enabled = canPick, onClick = { linking = false; vm.linkFolder(pid, kind, path.trim(), notConfigured) }) {
                    Text(stringResource(Res.string.work_link))
                }
            },
            dismissButton = { TextButton({ linking = false }) { Text(stringResource(Res.string.work_cancel)) } },
        )
    }
}

/** The project's chats (SPEC §54.2): shared and the person's private ones; they open in ERI Chat. */
@Composable
fun ProjectChats(ui: WorkUi, space: Space, pid: String) {
    val c = BrainTheme.colors
    val host = LocalWorkHost.current
    val hub = ui.hubs[pid]
    TabColumn(hub) { h ->
        if (h == null) return@TabColumn
        item {
            LabeledCard(stringResource(Res.string.work_ptab_chat)) {
                val chats = h.sections.chats?.conversations.orEmpty()
                if (chats.isEmpty()) Text(stringResource(Res.string.work_chats_none), style = BrainType.bodySmall, color = c.t2)
                chats.forEach { ch ->
                    LinkRow(ch.title.ifBlank { "…" }, if (ch.visibility == "private") stringResource(Res.string.work_private) else stringResource(Res.string.work_shared), c.lilac) {
                        host.openChat(ch.id, space.id)
                    }
                }
                SectionFailed(h, "chats")
                Spacer(Modifier.height(8.dp))
                BrainButton(stringResource(Res.string.work_new_chat), { host.newChat(space.id, pid, "project", null) }, filled = false, height = 44.dp)
            }
        }
    }
}

/** Who works on this project: whole-space members and those invited to it. */
@Composable
fun ProjectMembers(ui: WorkUi, pid: String) {
    val c = BrainTheme.colors
    // «Add member…»: the SAME sheet and routes as sharing from ERI Chat (the project's members, one source of truth)
    val sharing = LocalWorkHost.current.projectSharing
    val stub = remember(pid) { io.github.enricof64.eri.shared.history.HistoryProject(id = pid) }
    var sheet by remember(pid) { mutableStateOf(false) }
    androidx.compose.runtime.LaunchedEffect(pid, sharing, sharing?.enabled) {
        sharing?.start()
        if (sharing?.enabled == true) sharing.load(stub)
    }
    val shares = sharing?.shares?.get(pid)
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Gap.margin, end = Gap.margin, top = 4.dp, bottom = Gap.xxl),
    ) {
        item {
            LabeledCard(stringResource(Res.string.work_ptab_members)) {
                val ms = ui.members.filter { it.projectScope == "all" || pid in it.projects.keys }
                // people shared in just now (or by the chat) who the space list has not reloaded yet
                shares?.members?.filter { m -> ms.none { it.userId == m.userId } }?.forEach { m ->
                    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text(m.label, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                        Text(stringResource(Res.string.work_member_selected), style = BrainType.meta, color = c.t3)
                    }
                }
                if (sharing != null && sharing.enabled && shares?.isOwner == true) {
                    TextButton(onClick = { sheet = true }) { Text(stringResource(Res.string.work_member_add)) }
                }
                if (ms.isEmpty()) Text(stringResource(Res.string.work_members_unknown), style = BrainType.bodySmall, color = c.t2)
                ms.forEach { m ->
                    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text(m.displayName ?: m.userId, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                        Text(
                            listOfNotNull(roleName(m.role), if (m.projectScope == "selected") stringResource(Res.string.work_member_selected) else null, if (m.code == true) stringResource(Res.string.work_member_code) else null).joinToString(" · "),
                            style = BrainType.meta, color = c.t3,
                        )
                    }
                }
            }
        }
    }
    androidx.compose.runtime.LaunchedEffect(sheet, pid) { if (sheet && shares?.isOwner == true) sharing?.loadPeople(stub) }
    if (sheet && sharing != null && shares != null) {
        io.github.enricof64.eri.chatui.shared.ShareFolderSheet(
            shares = shares, myUserId = "", error = sharing.errorKey?.let { io.github.enricof64.eri.chat.ui.sharedErrorText(it) },
            people = sharing.people[pid], peopleLoading = pid !in sharing.people && pid !in sharing.peopleFailed,
            onInvite = { who, role -> sharing.invite(stub, who, role) },
            onRole = { m, role -> sharing.setRole(stub, m, role) },
            onRemove = { m -> sharing.remove(stub, m) },
            onDismiss = { sheet = false; sharing.clearError() },
        )
    }
}

@Composable
fun roleName(role: String): String = stringResource(
    when (role) {
        "owner" -> Res.string.work_role_owner
        "admin" -> Res.string.work_role_admin
        "guest" -> Res.string.work_role_guest
        else -> Res.string.work_role_member
    },
)

/**
 * «Architettura» (SPEC §98): the server's diagram in a locked viewer. Without a
 * docker-compose the diagram comes from the code graph (a note says so); with
 * no diagram, a sentence in words — never the server's internal reason code.
 */
@Composable
fun ProjectArchitectureTab(vm: WorkViewModel, ui: WorkUi, pid: String) {
    val c = BrainTheme.colors
    val dark = isSystemInDarkTheme()
    val lang = deviceLanguage().ifBlank { "it" }
    LaunchedEffect(pid, dark, lang) { vm.loadArchitecture(pid, dark, lang) }
    val view = ui.architecture[pid]
    val html = ui.architectureHtml[pid]
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Gap.margin, end = Gap.margin, top = 4.dp, bottom = Gap.xxl),
        verticalArrangement = Arrangement.spacedBy(Gap.cardGap),
    ) {
        val v = view?.data
        val page = html?.data
        when {
            v == null && view?.error != null -> item {
                LabeledCard(stringResource(Res.string.work_ptab_architecture)) {
                    Text(describeWorkError(view.error), style = BrainType.bodySmall, color = c.t2)
                    TextButton(onClick = { vm.loadArchitecture(pid, dark, lang) }) { Text(stringResource(Res.string.work_retry)) }
                }
            }
            v == null -> item { BrainCard { SkeletonLine(0.7f); Spacer(Modifier.height(8.dp)); SkeletonLine(0.5f) } }
            !v.available -> item {
                val text = stringResource(
                    when (io.github.enricof64.eri.shared.work.WorkProjectRules.archNotice(v.reason)) {
                        io.github.enricof64.eri.shared.work.ArchNotice.NOT_READY -> Res.string.work_arch_not_ready
                        io.github.enricof64.eri.shared.work.ArchNotice.NO_REPO -> Res.string.work_arch_no_repo
                        io.github.enricof64.eri.shared.work.ArchNotice.NO_PERMISSION -> Res.string.work_arch_no_permission
                        io.github.enricof64.eri.shared.work.ArchNotice.NOT_CONFIGURED -> Res.string.work_arch_not_configured
                        io.github.enricof64.eri.shared.work.ArchNotice.EMPTY_SCOPE -> Res.string.work_arch_empty_scope
                        io.github.enricof64.eri.shared.work.ArchNotice.UNAVAILABLE -> Res.string.work_arch_unavailable
                    },
                )
                LabeledCard(stringResource(Res.string.work_ptab_architecture)) {
                    Text(text, style = BrainType.body, color = c.t1)
                }
            }
            page != null -> {
                if (v.fallback == "code_graph") item {
                    Text(stringResource(Res.string.work_arch_fallback_code_graph), style = BrainType.meta, color = c.t3)
                }
                item {
                    androidx.compose.foundation.layout.Box(
                        Modifier.fillMaxWidth().height(480.dp)
                            .clip(androidx.compose.foundation.shape.RoundedCornerShape(Radii.field)),
                    ) {
                        LocalWorkHost.current.architecture?.invoke(page, "$pid-$dark-$lang", Modifier.fillMaxSize())
                    }
                }
            }
            html?.error != null -> item {
                LabeledCard(stringResource(Res.string.work_ptab_architecture)) {
                    Text(describeWorkError(html.error), style = BrainType.bodySmall, color = c.t2)
                    Spacer(Modifier.height(8.dp))
                    TextButton(onClick = { vm.loadArchitecture(pid, dark, lang) }) { Text(stringResource(Res.string.work_retry)) }
                }
            }
            else -> item { BrainCard { SkeletonLine(0.7f) } }
        }
    }
}
