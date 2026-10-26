package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material3.Icon
import androidx.compose.material3.ScrollableTabRow
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.artifacts.ArtifactWebView
import io.github.enricof64.eri.chat.projects.FolderLinkRow
import io.github.enricof64.eri.chat.projects.PrRow
import io.github.enricof64.eri.chat.projects.WorkProjectModel
import io.github.enricof64.eri.chat.projects.WorkProjectUi
import io.github.enricof64.eri.chat.projects.WorkTab
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.serialization.json.jsonPrimitive

data class WorkProjectActions(
    val onBack: () -> Unit,
    val onSelect: (WorkTab) -> Unit,
    val onRefresh: () -> Unit,
    val onMerge: (String) -> Unit,
    val onOpenUrl: (String) -> Unit,
    val onNewChat: () -> Unit,
    val onColor: (String?) -> Unit = {},
)

/**
 * The page of an ERI Work project in ERI Chat (SPEC §98.5): the dashboard's sections —
 * Chat, Codice, Architettura, Ticket, Cartelle. Its links are read-only here: they are
 * changed in ERI Work.
 */
@Composable
fun WorkProjectPage(
    p: HistoryProject,
    ui: WorkProjectUi,
    actions: WorkProjectActions,
    modifier: Modifier = Modifier,
    chats: LazyListScope.() -> Unit,
) {
    val c = BrainTheme.colors
    Column(modifier.fillMaxSize().background(c.bg)) {
        PageTopBar(p.name, actions.onBack, subtitle = stringResource(R.string.work_project_managed))
        val tabs = listOf(
            WorkTab.CHAT to stringResource(R.string.work_project_tab_chat),
            WorkTab.CODE to stringResource(R.string.work_project_tab_code),
            WorkTab.ARCHITECTURE to stringResource(R.string.work_project_tab_architecture),
            WorkTab.TICKETS to stringResource(R.string.work_project_tab_tickets),
            WorkTab.FOLDERS to stringResource(R.string.work_project_tab_folders),
            WorkTab.SETTINGS to stringResource(R.string.work_project_tab_settings),
        )
        ScrollableTabRow(
            selectedTabIndex = tabs.indexOfFirst { it.first == ui.tab }.coerceAtLeast(0),
            edgePadding = 16.dp, containerColor = c.bg, contentColor = c.t1, divider = {},
        ) {
            tabs.forEach { (tab, label) ->
                Tab(selected = ui.tab == tab, onClick = { actions.onSelect(tab) },
                    text = { Text(label, style = BrainType.label) })
            }
        }
        LazyColumn(
            Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 28.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            when (ui.tab) {
                WorkTab.CHAT -> {
                    item("new") {
                        BrainButton(stringResource(R.string.work_project_new_chat), onClick = actions.onNewChat,
                            icon = Icons.Rounded.Add, height = 40.dp)
                    }
                    chats()
                }
                WorkTab.CODE -> codeItems(ui, actions)
                WorkTab.ARCHITECTURE -> architectureItems(ui, actions)
                WorkTab.TICKETS -> ticketItems(ui, actions)
                WorkTab.FOLDERS -> folderItems(p, ui, actions)
                WorkTab.SETTINGS -> settingsItems(ui, actions)
            }
        }
    }
}

/** The hub not loaded yet, or failed: one line for the tab. True when the tab can draw. */
private fun LazyListScope.hubReady(ui: WorkProjectUi, actions: WorkProjectActions): Boolean {
    if (ui.hub.value != null) return true
    if (ui.hub.loading) item("loading") { Loading() } else item("error") { Failure(ui.hub.error, actions.onRefresh) }
    return false
}

private fun LazyListScope.codeItems(ui: WorkProjectUi, actions: WorkProjectActions) {
    if (!hubReady(ui, actions)) return
    val hub = ui.hub.value ?: return
    val code = hub.sections.code
    val forge = code?.forge
    item("primary") {
        Column {
            WpSection(stringResource(R.string.work_project_code_primary))
            val primary = code?.primary
            val repo = listOfNotNull(primary?.owner, primary?.repo).joinToString("/").ifBlank { null }
            Line(Icons.Rounded.Code, repo ?: stringResource(R.string.work_project_code_unavailable, forge?.reason ?: "no_primary"),
                primary?.provider)
        }
    }
    val prs = WorkProjectModel.prRows(code)
    item("prs") { WpSection(stringResource(R.string.work_project_prs)) }
    if (prs.isEmpty()) item("prs-none") { Muted(stringResource(R.string.work_project_pr_empty)) }
    items(prs, key = { "pr-${it.number}" }) { pr -> PrLine(pr, pr.sessionId in ui.merging, actions) }
    val branches = forge?.branches.orEmpty().mapNotNull { runCatching { it["name"]?.jsonPrimitive?.content }.getOrNull() }
    if (branches.isNotEmpty()) item("branches") {
        Column {
            WpSection(stringResource(R.string.work_project_code_branches))
            Muted(branches.joinToString(" · "))
        }
    }
    val local = WorkProjectModel.localFolders(hub.project.links)
    if (local.isNotEmpty()) {
        item("local") { WpSection(stringResource(R.string.work_project_code_local_folder)) }
        items(local, key = { "local-$it" }) { Line(Icons.Rounded.Folder, it, null) }
    }
    val graph = ui.graph?.value
    if (graph != null && graph.rows.isNotEmpty()) {
        item("graph") { WpSection(stringResource(R.string.work_project_code_graph)) }
        items(graph.rows.take(20), key = { "g-${it.sha}" }) { row ->
            val labels = row.labels.joinToString(" ") { "[${it.name}]" }
            Text("${"│ ".repeat(row.lane.coerceIn(0, 6))}● ${row.short} ${row.subject} $labels".trim(),
                style = BrainType.meta.copy(fontSize = 11.5.sp), color = BrainTheme.colors.t2, maxLines = 1,
                overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun PrLine(pr: PrRow, merging: Boolean, actions: WorkProjectActions) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(16.dp)
    Row(
        Modifier.fillMaxWidth().clip(shape).border(1.dp, c.line, shape)
            .clickable(enabled = pr.url != null) { pr.url?.let(actions.onOpenUrl) }.padding(12.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text("#${pr.number} ${pr.title}", style = BrainType.cardTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            val ci = when (pr.ci) {
                "success" -> stringResource(R.string.work_project_ci_success)
                "failure" -> stringResource(R.string.work_project_ci_failure)
                "pending" -> stringResource(R.string.work_project_ci_pending)
                else -> stringResource(R.string.work_project_ci_none)
            }
            val draft = if (pr.draft) stringResource(R.string.work_project_draft) else null
            Text(listOfNotNull(pr.head, "CI: $ci", draft).joinToString(" · "), style = BrainType.meta,
                color = when (pr.ci) {
                    "success" -> c.aqua
                    "failure" -> c.rose
                    "pending" -> c.amber
                    else -> c.t3
                })
        }
        val session = pr.sessionId
        if (pr.mergeReady && session != null) {
            BrainButton(stringResource(R.string.work_project_code_pr_merge), onClick = { actions.onMerge(session) },
                height = 36.dp, enabled = !merging)
        }
    }
}

private fun LazyListScope.architectureItems(ui: WorkProjectUi, actions: WorkProjectActions) {
    val html = ui.architectureHtml?.value
    val a = ui.architecture
    when {
        html != null -> item("arch") {
            Box(Modifier.fillMaxWidth().height(460.dp).clip(RoundedCornerShape(16.dp))) {
                ArtifactWebView(html = html, documentKey = "arch-${ui.projectId}", background = BrainTheme.colors.s1,
                    onRendererGone = actions.onRefresh, modifier = Modifier.fillMaxSize())
            }
        }
        a == null || a.loading || ui.architectureHtml?.loading == true -> item("loading") { Loading() }
        a.error != null -> item("error") { Failure(a.error, actions.onRefresh) }
        a.value?.available != true -> item("none") {
            Muted(stringResource(R.string.work_project_arch_unavailable, a.value?.reason ?: "unavailable"))
        }
        else -> item("error") { Failure(ui.architectureHtml?.error, actions.onRefresh) }
    }
}

private fun LazyListScope.ticketItems(ui: WorkProjectUi, actions: WorkProjectActions) {
    val t = ui.tickets
    val list = t?.value
    when {
        t == null || (t.loading && list == null) -> item("loading") { Loading() }
        list == null -> item("error") { Failure(t.error, actions.onRefresh) }
        list.isEmpty() -> item("none") { Muted(stringResource(R.string.work_project_tickets_empty)) }
        else -> items(list, key = { it.id }) { tk ->
            Line(Icons.Rounded.Description, listOf(tk.key, tk.title).filter { it.isNotBlank() }.joinToString(" "), tk.status)
        }
    }
}

private fun LazyListScope.settingsItems(ui: WorkProjectUi, actions: WorkProjectActions) {
    item("color-section") {
        WpSection(stringResource(R.string.work_project_color))
    }
    item("color-swatches") {
        Row(
            Modifier.fillMaxWidth().padding(vertical = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            val currentColor = ui.hub.value?.project?.color
            WorkProjectModel.PROJECT_COLORS.forEach { hex ->
                ColorSwatch(hex, hex == currentColor, ui.savingColor) {
                    actions.onColor(hex)
                }
            }
        }
    }
    item("color-clear") {
        BrainButton(
            stringResource(R.string.work_project_color_none),
            onClick = { actions.onColor(null) },
            filled = false,
            height = 36.dp,
            enabled = !ui.savingColor
        )
    }
    item("color-note") {
        Muted(stringResource(R.string.work_project_color_note))
    }
}

@Composable
private fun ColorSwatch(hex: String, selected: Boolean, saving: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val color = runCatching { androidx.compose.ui.graphics.Color(android.graphics.Color.parseColor(hex)) }
        .getOrDefault(androidx.compose.ui.graphics.Color.Gray)
    val shape = RoundedCornerShape(16.dp)
    val ring = if (selected) Modifier.border(3.dp, c.t1, shape) else Modifier
    Box(
        Modifier
            .size(32.dp)
            .clip(shape)
            .background(color)
            .then(ring)
            .clickable(enabled = !saving) { onClick() }
            .semantics { contentDescription = hex; this.selected = selected },
        contentAlignment = Alignment.Center,
    ) {}
}

private fun LazyListScope.folderItems(p: HistoryProject, ui: WorkProjectUi, actions: WorkProjectActions) {
    if (!hubReady(ui, actions)) return
    val hub = ui.hub.value ?: return
    val rows = WorkProjectModel.folderRows(hub.project.links, p.knowledgeFolders) +
        WorkProjectModel.localFolders(hub.project.links).map { FolderLinkRow("code_path", it) }
    if (rows.isEmpty()) item("none") { Muted(stringResource(R.string.work_project_folders_none)) }
    items(rows, key = { "f-${it.kind}-${it.ref}" }) { f ->
        val (icon, kind) = when (f.kind) {
            "nextcloud_folder" -> Icons.Rounded.FolderOpen to stringResource(R.string.work_project_folder_nextcloud)
            "note_folder" -> Icons.Rounded.Description to stringResource(R.string.work_project_folder_notes)
            "code_path" -> Icons.Rounded.Folder to stringResource(R.string.work_project_folder_server)
            else -> Icons.Rounded.Folder to stringResource(R.string.work_project_folder_chat)
        }
        Line(icon, f.ref, kind)
    }
    item("note") {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
            modifier = Modifier.padding(top = 8.dp)) {
            Icon(Icons.Rounded.Lock, null, Modifier.size(14.dp), tint = BrainTheme.colors.t3)
            Muted(stringResource(R.string.work_project_folders_read_only))
        }
    }
}

@Composable
private fun WpSection(text: String) = Overline(text, Modifier.padding(top = 10.dp, bottom = 2.dp))

@Composable
private fun Muted(text: String) = Text(text, style = BrainType.meta, color = BrainTheme.colors.t3)

@Composable
private fun Line(icon: ImageVector, title: String, meta: String?) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Icon(icon, null, Modifier.size(18.dp), tint = c.t2)
        Column(Modifier.weight(1f)) {
            Text(title, style = BrainType.bodySmall, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (!meta.isNullOrBlank()) Text(meta, style = BrainType.meta, color = c.t3, maxLines = 1)
        }
    }
}

@Composable
private fun Failure(error: String?, onRetry: () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(error ?: "", style = BrainType.bodySmall, color = BrainTheme.colors.rose)
        BrainButton(stringResource(R.string.work_project_retry), onClick = onRetry, filled = false, height = 36.dp)
    }
}
