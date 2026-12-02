// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import io.github.enricof64.eri.core.onboarding.generated.resources.Res as CoreRes
import io.github.enricof64.eri.core.onboarding.generated.resources.work_project_tab_maps
import androidx.compose.foundation.horizontalScroll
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
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.history.NewProjectKind
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceProject
import io.github.enricof64.eri.shared.work.ProjectLink
import io.github.enricof64.eri.shared.history.ProjectCapabilities
import io.github.enricof64.eri.shared.history.allows
import io.github.enricof64.eri.chatui.relativeTimeSpan
import io.github.enricof64.eri.shared.work.WorkRules
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.SkeletonLine
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import io.github.enricof64.eri.ui.theme.Space as Gap
import org.jetbrains.compose.resources.stringResource
import org.jetbrains.compose.resources.pluralStringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

/** Progetti (mockup): the space's projects with open tickets, a PR/CI chip and the last activity. */
@Composable
fun WorkProjects(
    vm: WorkViewModel, ui: WorkUi, space: Space, onOpen: (String) -> Unit,
    /** SPEC §95.7: the project's space as a small label, only with two or more work spaces. */
    spaceLabel: (String) -> String? = { null },
) {
    val c = BrainTheme.colors
    val tint = workTint(space)
    var creating by remember { mutableStateOf(false) }
    val openByProject = ui.allOpen.data.orEmpty().groupBy { it.project?.id }
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Gap.margin, end = Gap.margin, top = 8.dp, bottom = Gap.xxl),
        verticalArrangement = Arrangement.spacedBy(Gap.cardGap),
    ) {
        val ps = ui.projects.data
        when {
            ps == null && ui.projects.error != null -> item {
                Text(describeWorkError(ui.projects.error), style = BrainType.bodySmall, color = c.t2)
            }
            ps == null -> item { BrainCard { SkeletonLine(0.6f); Spacer(Modifier.height(8.dp)); SkeletonLine(0.4f) } }
            ps.isEmpty() -> item { Text(stringResource(Res.string.work_projects_none), style = BrainType.bodySmall, color = c.t2) }
            else -> items(ps, key = { it.id }) { p ->
                val open = openByProject[p.id].orEmpty()
                val code = ui.code[p.id]
                val prs = code?.forge?.pulls?.size
                val ci = WorkRules.ciState(code?.forge)
                val links = projectLinks(p)
                val (primary, mirrors) = WorkRules.repos(links)
                BrainCard(onClick = { onOpen(p.id) }) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        ProjectBadge(p.name, tint)
                        Column(Modifier.weight(1f)) {
                            Text(p.name, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            val repo = primary?.ref?.let(::repoShort)?.let { r -> if (mirrors.isNotEmpty()) stringResource(Res.string.work_repo_with_mirror, r) else r }
                            Text(listOfNotNull(repo ?: stringResource(Res.string.work_no_repo), spaceLabel(p.id)).joinToString(" · "),
                                style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                    Spacer(Modifier.height(10.dp))
                    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        MiniChip(pluralStringResource(Res.plurals.work_open_tickets, open.size, open.size))
                        when {
                            ci == "failed" -> MiniChip(stringResource(Res.string.work_ci_red), c.rose)
                            prs != null && prs > 0 -> MiniChip(pluralStringResource(Res.plurals.work_prs, prs, prs), c.lilac)
                            prs == 0 -> MiniChip(stringResource(Res.string.work_no_prs))
                        }
                        open.maxOfOrNull { it.updatedAt.orEmpty() }?.takeIf { it.isNotBlank() }?.let { MiniChip(relative(it)) }
                    }
                }
            }
        }
        item {
            BrainButton(stringResource(Res.string.work_new_project), { creating = true }, filled = false, height = 44.dp, modifier = Modifier.fillMaxWidth())
        }
    }
    if (creating) {
        var name by remember { mutableStateOf("") }
        // SPEC §112: null = the plain project (as before); a kind = with its code (repo, fork, local folder)
        var kind by remember { mutableStateOf<NewProjectKind?>(null) }
        AlertDialog(
            onDismissRequest = { creating = false },
            title = { Text(stringResource(Res.string.work_new_project)) },
            text = {
                Column {
                    OutlinedTextField(name, { name = it }, singleLine = true, label = { Text(stringResource(Res.string.work_project_name)) })
                    Spacer(Modifier.height(Gap.sm))
                    NewProjectKindChips(kind) { kind = it }
                }
            },
            confirmButton = {
                TextButton(enabled = name.isNotBlank() || kind == NewProjectKind.FORK, onClick = {
                    creating = false
                    val k = kind
                    if (k == null) vm.createProject(name.trim()) { onOpen(it) } else vm.openNewProject(k, name.trim())
                }) { Text(stringResource(if (kind == null) Res.string.work_create else Res.string.work_np_continue)) }
            },
            dismissButton = { TextButton({ creating = false }) { Text(stringResource(Res.string.work_cancel)) } },
        )
    }
    ui.newProject?.let { WorkNewProjectDialog(it, vm, onOpen) }
}

/** The project's links from the projects list (they are JSON there). */
fun projectLinks(p: SpaceProject): List<ProjectLink> = p.links.mapNotNull { el ->
    val o = el as? JsonObject ?: return@mapNotNull null
    ProjectLink(
        kind = (o["kind"] as? JsonPrimitive)?.contentOrNull.orEmpty(),
        ref = (o["ref"] as? JsonPrimitive)?.contentOrNull.orEmpty(),
        role = (o["role"] as? JsonPrimitive)?.contentOrNull,
    )
}

/** `https://github.com/acme/app(.git)` → `github · acme/app`. */
fun repoShort(url: String): String {
    val u = url.removeSuffix(".git").removePrefix("https://").removePrefix("http://").substringAfter('@')
    val host = u.substringBefore('/').substringBefore(':').removePrefix("www.").substringBefore('.')
    val path = u.substringAfter('/', "").trim('/')
    return if (path.isBlank()) host else "$host · $path"
}

@Composable
fun relative(iso: String): String = runCatching {
    relativeTimeSpan(kotlin.time.Instant.parse(iso).toEpochMilliseconds() / 1000.0)
}.getOrDefault(iso.take(10))

/**
 * One project: the HOME (Panoramica: section cards + the dashboard cards) and, one tap away, its sections. Inside a section a
 * compact bar (back to home + a sheet of all sections) replaces the old row of scrolling chips; the sections follow the project's links.
 */
@Composable
fun ProjectPage(vm: WorkViewModel, ui: WorkUi, space: Space, pid: String, tab: ProjectTab, onTab: (ProjectTab) -> Unit, onTicket: (String) -> Unit) {
    LaunchedEffect(pid) { vm.openProject(pid) }
    val host = LocalWorkHost.current
    // the sections follow the project's links: no linked code base, no Tickets / Code / Architecture / Maps (null = unknown: all)
    val caps = ui.projects.data?.firstOrNull { it.id == pid }?.capabilities
    // Architettura and Mappe need the platform's locked web view: a platform without one does not offer them
    val platform = PlatformSections(files = host.files != null, architecture = host.architecture != null, maps = host.maps != null,
        wiki = host.wiki != null && host.wikiAvailable())
    val sections = ProjectSections.visible(caps, platform)
    val shownTab = ProjectSections.shown(tab, caps, platform)
    // hoisted here: the page survives a section switch (see ProjectSections.contentKey), so the home keeps its scroll position
    val homeState = androidx.compose.foundation.lazy.rememberLazyListState()
    Column(Modifier.fillMaxSize()) {
        if (shownTab != ProjectTab.PANORAMICA) ProjectSectionBar(shownTab, sections, onHome = { onTab(ProjectTab.PANORAMICA) }, onPick = onTab)
        Column(Modifier.weight(1f).fillMaxWidth()) {
            when (shownTab) {
                ProjectTab.PANORAMICA -> ProjectOverview(vm, ui, space, pid, onTicket, homeState, sections, onTab)
                ProjectTab.TICKET -> ProjectBoard(vm, ui, space, pid, onTicket)
                ProjectTab.CODICE -> ProjectCodeTab(vm, ui, space, pid)
                ProjectTab.FILE -> host.files?.invoke(vm, pid, ui.projects.data?.firstOrNull { it.id == pid }?.name.orEmpty())
                ProjectTab.ARCHITETTURA -> ProjectArchitectureTab(vm, ui, pid)
                ProjectTab.MAPPE -> host.maps?.invoke(space.id, pid)
                ProjectTab.NOTE -> ProjectFolderTab(vm, ui, space, pid, "note_folder")
                ProjectTab.DOCUMENTI -> ProjectFolderTab(vm, ui, space, pid, "nextcloud_folder")
                ProjectTab.CHAT -> ProjectChats(ui, space, pid)
                ProjectTab.MEMBRI -> ProjectMembers(ui, pid)
                ProjectTab.WIKI -> host.wiki?.invoke(space.id, pid)
            }
        }
    }
}

/** Base tabs are always offered; the code tabs only when the project's links add them ([ProjectCapabilities]). */
internal fun ProjectTab.offered(caps: ProjectCapabilities?): Boolean = when (this) {
    ProjectTab.TICKET -> caps.allows { it.tickets }
    ProjectTab.CODICE -> caps.allows { it.code }
    ProjectTab.ARCHITETTURA -> caps.allows { it.architecture }
    ProjectTab.MAPPE -> caps.allows { it.maps }
    else -> true
}

@Composable
internal fun projectTabLabel(t: ProjectTab): String = when (t) {
    ProjectTab.PANORAMICA -> stringResource(Res.string.work_ptab_overview)
    ProjectTab.TICKET -> stringResource(Res.string.work_ptab_tickets)
    ProjectTab.CODICE -> stringResource(Res.string.work_ptab_code)
    ProjectTab.FILE -> stringResource(Res.string.work_ptab_files)
    ProjectTab.ARCHITETTURA -> stringResource(Res.string.work_ptab_architecture)
    ProjectTab.MAPPE -> stringResource(CoreRes.string.work_project_tab_maps)
    ProjectTab.NOTE -> stringResource(Res.string.work_ptab_notes)
    ProjectTab.DOCUMENTI -> stringResource(Res.string.work_ptab_docs)
    ProjectTab.CHAT -> stringResource(Res.string.work_ptab_chat)
    ProjectTab.MEMBRI -> stringResource(Res.string.work_ptab_members)
    ProjectTab.WIKI -> stringResource(Res.string.work_ptab_wiki)
}
