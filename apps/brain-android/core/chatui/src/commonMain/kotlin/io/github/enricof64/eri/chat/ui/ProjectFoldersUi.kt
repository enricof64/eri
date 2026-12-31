// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.OpenInNew
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Cloud
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Sync
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.AssistChipDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
import androidx.compose.material3.InputChipDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.ScrollableTabRow
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.intl.Locale
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlin.math.roundToLong
import io.github.enricof64.eri.chat.projects.FolderPanelUi
import io.github.enricof64.eri.chat.projects.PreviewUi
import io.github.enricof64.eri.chat.projects.ProjectFilesUi
import io.github.enricof64.eri.chat.projects.SaveUi
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.cancel
import io.github.enricof64.eri.chatui.resources.chat_retry
import io.github.enricof64.eri.chatui.resources.pf_add_folder
import io.github.enricof64.eri.chatui.resources.pf_all_files
import io.github.enricof64.eri.chatui.resources.pf_chat_files
import io.github.enricof64.eri.chatui.resources.pf_choose
import io.github.enricof64.eri.chatui.resources.pf_choose_this
import io.github.enricof64.eri.chatui.resources.pf_chosen
import io.github.enricof64.eri.chatui.resources.pf_close
import io.github.enricof64.eri.chatui.resources.pf_done
import io.github.enricof64.eri.chatui.resources.pf_empty_folder
import io.github.enricof64.eri.chatui.resources.pf_field_help
import io.github.enricof64.eri.chatui.resources.pf_field_label
import io.github.enricof64.eri.chatui.resources.pf_files_title
import io.github.enricof64.eri.chatui.resources.pf_from_project
import io.github.enricof64.eri.chatui.resources.pf_idx_indexed
import io.github.enricof64.eri.chatui.resources.pf_idx_indexed_on
import io.github.enricof64.eri.chatui.resources.pf_idx_not_indexed
import io.github.enricof64.eri.chatui.resources.pf_idx_stale
import io.github.enricof64.eri.chatui.resources.pf_link_folder
import io.github.enricof64.eri.chatui.resources.pf_local_setup
import io.github.enricof64.eri.chatui.resources.pf_nc_not_configured
import io.github.enricof64.eri.chatui.resources.pf_nc_setup
import io.github.enricof64.eri.chatui.resources.pf_no_match
import io.github.enricof64.eri.chatui.resources.pf_no_subfolders
import io.github.enricof64.eri.chatui.resources.pf_open_in_nextcloud
import io.github.enricof64.eri.chatui.resources.pf_panel_empty
import io.github.enricof64.eri.chatui.resources.pf_panel_title
import io.github.enricof64.eri.chatui.resources.pf_picker_title
import io.github.enricof64.eri.chatui.resources.pf_preview_truncated
import io.github.enricof64.eri.chatui.resources.pf_preview_unavailable
import io.github.enricof64.eri.chatui.resources.pf_provider_local
import io.github.enricof64.eri.chatui.resources.pf_provider_nextcloud
import io.github.enricof64.eri.chatui.resources.pf_provider_off
import io.github.enricof64.eri.chatui.resources.pf_reindex
import io.github.enricof64.eri.chatui.resources.pf_reindex_done
import io.github.enricof64.eri.chatui.resources.pf_reindex_error
import io.github.enricof64.eri.chatui.resources.pf_reindex_help
import io.github.enricof64.eri.chatui.resources.pf_reindex_running
import io.github.enricof64.eri.chatui.resources.pf_remove_folder
import io.github.enricof64.eri.chatui.resources.pf_root
import io.github.enricof64.eri.chatui.resources.pf_save_confirm
import io.github.enricof64.eri.chatui.resources.pf_save_exists
import io.github.enricof64.eri.chatui.resources.pf_save_filename
import io.github.enricof64.eri.chatui.resources.pf_save_title
import io.github.enricof64.eri.chatui.resources.pf_save_where
import io.github.enricof64.eri.chatui.resources.pf_search_hint
import io.github.enricof64.eri.chatui.resources.pf_selected
import io.github.enricof64.eri.chatui.resources.pf_text_rag
import io.github.enricof64.eri.chatui.resources.pf_text_rag_stale
import io.github.enricof64.eri.chatui.resources.pf_up
import io.github.enricof64.eri.chatui.resources.pf_reindex_skipped
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.shared.history.ChatFolder
import io.github.enricof64.eri.shared.history.Citation
import io.github.enricof64.eri.shared.history.FileIndex
import io.github.enricof64.eri.shared.history.FolderPicker
import io.github.enricof64.eri.shared.history.FolderPickerState
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.shared.history.ProjectFileEntry
import io.github.enricof64.eri.shared.history.ReindexStatus
import io.github.enricof64.eri.ui.theme.Space

// Project folders (SPEC §21.7): field of the project settings, folder picker,
// "File del progetto", preview, citation chips, "save in the project folder".
// Two sources (§21.10): Nextcloud and the read-only server folders.

/** Icon of a source: a cloud for Nextcloud, a server for the server folders. */
fun providerIcon(provider: String?): ImageVector =
    if (provider == KnowledgeFolder.PROVIDER_LOCAL) Icons.Rounded.Dns else Icons.Rounded.Cloud

@Composable
private fun providerLabel(provider: String): String = stringResource(
    if (provider == KnowledgeFolder.PROVIDER_LOCAL) Res.string.pf_provider_local else Res.string.pf_provider_nextcloud)

/** «Cartella Nextcloud» in the project dialog: the linked folders as chips and «Aggiungi». */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ProjectFolderField(folders: List<KnowledgeFolder>, onAdd: () -> Unit, onRemove: (KnowledgeFolder) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
        Text(stringResource(Res.string.pf_field_label), style = MaterialTheme.typography.labelMedium)
        Text(stringResource(Res.string.pf_field_help), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            folders.forEach { f ->
                InputChip(
                    selected = false, onClick = { onRemove(f) },
                    label = { Text(f.path, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 220.dp)) },
                    leadingIcon = { Icon(providerIcon(f.provider), providerLabel(f.provider), Modifier.size(InputChipDefaults.IconSize)) },
                    trailingIcon = { Icon(Icons.Rounded.Close, stringResource(Res.string.pf_remove_folder), Modifier.size(InputChipDefaults.IconSize)) },
                )
            }
            if (folders.size < FolderPicker.MAX) {
                AssistChip(onClick = onAdd, label = { Text(stringResource(Res.string.pf_add_folder)) },
                    leadingIcon = { Icon(Icons.Rounded.Add, null, Modifier.size(AssistChipDefaults.IconSize)) })
            }
        }
    }
}

/** The picker: breadcrumbs, sub-folders, search (case and accents do not matter), «Scegli questa cartella». */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun FolderPickerDialog(
    s: FolderPickerState,
    onBrowse: (String) -> Unit,
    onUp: () -> Unit,
    onSearch: (String) -> Unit,
    onChoose: (String?) -> Unit,
    onRemove: (KnowledgeFolder) -> Unit,
    onDone: () -> Unit,
    onCancel: () -> Unit,
    onProvider: (String) -> Unit = {},
    title: String? = null,
) {
    AlertDialog(
        onDismissRequest = onCancel,
        title = { Text(title ?: stringResource(Res.string.pf_picker_title)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                // every source, also a Nextcloud that is not connected: the user sees what exists
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    s.tabs.forEach { (pv, ok) ->
                        FilterChip(selected = pv == s.provider, onClick = { onProvider(pv) },
                            label = { Text(if (ok) providerLabel(pv) else providerLabel(pv) + " · " + stringResource(Res.string.pf_provider_off), maxLines = 1) },
                            leadingIcon = { Icon(if (ok) providerIcon(pv) else Icons.Rounded.CloudOff, null, Modifier.size(18.dp)) })
                    }
                }
                if (s.configured == false && !s.loading) {
                    ProviderSetup(s.provider)
                    return@Column
                }
                OutlinedTextField(
                    s.query, onSearch, singleLine = true, modifier = Modifier.fillMaxWidth(),
                    leadingIcon = { Icon(Icons.Rounded.Search, null) },
                    placeholder = { Text(stringResource(Res.string.pf_search_hint)) },
                )
                if (!s.searching) {
                    Row(Modifier.horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically) {
                        if (s.parent != null) IconButton(onClick = onUp, modifier = Modifier.size(32.dp)) {
                            Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.pf_up), Modifier.size(18.dp))
                        }
                        FolderPicker.breadcrumbs(s.path).forEachIndexed { i, (name, path) ->
                            if (i > 0) Text("›", color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 2.dp))
                            TextButton(onClick = { onBrowse(path) }, contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 4.dp)) {
                                Text(if (path == "/") stringResource(Res.string.pf_root) else name, maxLines = 1)
                            }
                        }
                    }
                }
                LazyColumn(Modifier.heightIn(min = 120.dp, max = 320.dp)) {
                    when {
                        s.loading -> item("load") {
                            Row(Modifier.fillMaxWidth().padding(Space.lg), horizontalArrangement = Arrangement.Center) { CircularProgressIndicator(Modifier.size(28.dp)) }
                        }
                        s.error != null -> item("err") { Text(s.error.orEmpty(), color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(Space.sm)) }
                        s.folders.isEmpty() -> item("empty") {
                            Text(stringResource(if (s.searching) Res.string.pf_no_match else Res.string.pf_no_subfolders),
                                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(Space.sm))
                        }
                        else -> items(s.folders, key = { it.path }) { f ->
                            Row(Modifier.fillMaxWidth().clickable { onBrowse(f.path) }.padding(vertical = Space.xs), verticalAlignment = Alignment.CenterVertically) {
                                Icon(Icons.Rounded.Folder, null, Modifier.size(20.dp), tint = MaterialTheme.colorScheme.secondary)
                                Spacer(Modifier.width(Space.sm))
                                Column(Modifier.weight(1f)) {
                                    Text(f.name, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                    if (s.searching) Text(f.path, style = MaterialTheme.typography.labelSmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                }
                                if (s.isSelected(f.path)) Icon(Icons.Rounded.CheckCircle, stringResource(Res.string.pf_chosen), Modifier.size(18.dp), tint = MaterialTheme.colorScheme.primary)
                                else if (!s.full) TextButton(onClick = { onChoose(f.path) }) { Text(stringResource(Res.string.pf_choose)) }
                            }
                        }
                    }
                }
                if (!s.searching && s.path != "/") {
                    OutlinedButton(onClick = { onChoose(null) }, enabled = !s.full && !s.isSelected(s.path), modifier = Modifier.fillMaxWidth()) {
                        Text(stringResource(if (s.isSelected(s.path)) Res.string.pf_chosen else Res.string.pf_choose_this), maxLines = 1)
                    }
                }
                if (s.selected.isNotEmpty()) {
                    HorizontalDivider()
                    Text(stringResource(Res.string.pf_selected, s.selected.size, FolderPicker.MAX), style = MaterialTheme.typography.labelMedium)
                    s.selected.forEach { f ->
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(providerIcon(f.provider), providerLabel(f.provider), Modifier.size(16.dp))
                            Spacer(Modifier.width(Space.xs))
                            Text(f.path, style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                            IconButton(onClick = { onRemove(f) }, modifier = Modifier.size(28.dp)) {
                                Icon(Icons.Rounded.Close, stringResource(Res.string.pf_remove_folder), Modifier.size(16.dp))
                            }
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDone) { Text(stringResource(Res.string.pf_done)) } },
        dismissButton = { TextButton(onClick = onCancel) { Text(stringResource(Res.string.cancel)) } },
    )
}

/** A source that is not connected for this account: what it would take (SPEC §21.7). */
@Composable
private fun ProviderSetup(provider: String) {
    Column(Modifier.fillMaxWidth().padding(vertical = Space.sm), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
        Text(stringResource(Res.string.pf_nc_not_configured).takeIf { provider != KnowledgeFolder.PROVIDER_LOCAL } ?: providerLabel(provider),
            style = MaterialTheme.typography.titleSmall)
        Text(stringResource(if (provider == KnowledgeFolder.PROVIDER_LOCAL) Res.string.pf_local_setup else Res.string.pf_nc_setup),
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/** The folders a chat works with, under its top bar (SPEC §21.11): its project's (not removable here) and its own. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ChatFolderBar(folders: List<ChatFolder>, onRemove: ((KnowledgeFolder) -> Unit)?, onAdd: (() -> Unit)?, onFiles: (() -> Unit)?) {
    if (folders.isEmpty()) return
    FlowRow(Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = 2.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        val fromProject = stringResource(Res.string.pf_from_project)
        folders.forEach { cf ->
            val f = cf.folder
            InputChip(
                selected = false, onClick = { if (!cf.fromProject) onRemove?.invoke(f) else onFiles?.invoke() },
                label = { Text(f.name, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 180.dp)) },
                leadingIcon = { Icon(providerIcon(f.provider), providerLabel(f.provider), Modifier.size(InputChipDefaults.IconSize)) },
                trailingIcon = if (!cf.fromProject && onRemove != null) {
                    { Icon(Icons.Rounded.Close, stringResource(Res.string.pf_remove_folder), Modifier.size(InputChipDefaults.IconSize)) }
                } else if (cf.fromProject) {
                    { Text(fromProject, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                } else null,
            )
        }
        onFiles?.let { AssistChip(onClick = it, label = { Text(stringResource(Res.string.pf_chat_files)) },
            leadingIcon = { Icon(Icons.Rounded.FolderOpen, null, Modifier.size(AssistChipDefaults.IconSize)) }) }
        if (onAdd != null && folders.size < FolderPicker.MAX) {
            AssistChip(onClick = onAdd, label = { Text(stringResource(Res.string.pf_link_folder)) },
                leadingIcon = { Icon(Icons.Rounded.Add, null, Modifier.size(AssistChipDefaults.IconSize)) })
        }
    }
}

/**
 * «Cartelle e file» at the top of a project (SPEC §21.7): an empty state with
 * «Collega cartella», or the folders as chips (source icon, path, ✕) and the
 * first level of the selected one.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ProjectFoldersPanel(
    folders: List<KnowledgeFolder>,
    panel: FolderPanelUi?,
    onLink: () -> Unit,
    onRemove: (KnowledgeFolder) -> Unit,
    onFolder: (Int) -> Unit,
    onEntry: (Int, ProjectFileEntry) -> Unit,
    onAll: (Int) -> Unit,
    modifier: Modifier = Modifier,
) {
    androidx.compose.material3.Surface(color = MaterialTheme.colorScheme.surfaceContainerLow, shape = MaterialTheme.shapes.large, modifier = modifier.fillMaxWidth()) {
        Column(Modifier.padding(Space.md), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.FolderOpen, null, Modifier.size(20.dp), tint = MaterialTheme.colorScheme.secondary)
                Spacer(Modifier.width(Space.sm))
                Text(stringResource(Res.string.pf_panel_title), style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
                if (folders.isNotEmpty() && folders.size < FolderPicker.MAX) TextButton(onClick = onLink) {
                    Icon(Icons.Rounded.Add, null, Modifier.size(16.dp)); Spacer(Modifier.width(Space.xs)); Text(stringResource(Res.string.pf_link_folder))
                }
            }
            if (folders.isEmpty()) {
                Text(stringResource(Res.string.pf_panel_empty), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                androidx.compose.material3.Button(onClick = onLink) {
                    Icon(Icons.Rounded.Add, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text(stringResource(Res.string.pf_link_folder))
                }
                return@Column
            }
            val selected = panel?.folder ?: 0
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                folders.forEachIndexed { i, f ->
                    InputChip(
                        selected = i == selected, onClick = { onFolder(i) },
                        label = { Text(f.path, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 220.dp)) },
                        leadingIcon = { Icon(providerIcon(f.provider), providerLabel(f.provider), Modifier.size(InputChipDefaults.IconSize)) },
                        trailingIcon = {
                            Icon(Icons.Rounded.Close, stringResource(Res.string.pf_remove_folder),
                                Modifier.size(InputChipDefaults.IconSize).clickable { onRemove(f) })
                        },
                    )
                }
            }
            when {
                panel == null || panel.loading -> Row(Modifier.fillMaxWidth().padding(Space.sm), horizontalArrangement = Arrangement.Center) {
                    CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp)
                }
                panel.error != null -> Text(panel.error, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                panel.entries.isEmpty() -> Text(stringResource(Res.string.pf_empty_folder), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                else -> Column {
                    panel.entries.take(PANEL_ROWS).forEach { e -> FileRow(e) { onEntry(selected, e) } }
                }
            }
            TextButton(onClick = { onAll(selected) }) { Text(stringResource(Res.string.pf_all_files)) }
        }
    }
}

private const val PANEL_ROWS = 8

class ProjectFilesActions(
    val onBack: () -> Unit,
    val onFolder: (Int) -> Unit,
    val onOpen: (ProjectFileEntry) -> Unit,
    val onUp: () -> Unit,
    val onRetry: () -> Unit,
    val onReindex: () -> Unit,
)

/** «File del progetto»: the project's folders as tabs, the entries of the current one, the index refresh. */
@Composable
fun ProjectFilesScreen(
    f: ProjectFilesUi,
    actions: ProjectFilesActions,
    modifier: Modifier = Modifier,
    /** The platform's back gesture: Android passes `{ h -> BackHandler(onBack = h) }`, iOS has none. */
    back: @Composable (onBack: () -> Unit) -> Unit = {},
) {
    back { if (f.inSubFolder) actions.onUp() else actions.onBack() }
    AutomationScaffold(stringResource(Res.string.pf_files_title, f.projectName), actions.onBack, modifier, actions = {
        IconButton(onClick = actions.onRetry) { Icon(Icons.Rounded.Refresh, stringResource(Res.string.chat_retry)) }
    }) {
        Column(Modifier.fillMaxSize()) {
            if (f.folders.size > 1) {
                ScrollableTabRow(selectedTabIndex = f.folders.indexOfFirst { it.index == f.folder }.coerceAtLeast(0), edgePadding = Space.md) {
                    f.folders.forEach { ref ->
                        Tab(selected = ref.index == f.folder, onClick = { actions.onFolder(ref.index) },
                            text = { Text(KnowledgeFolder(ref.provider, ref.path).name, maxLines = 1) },
                            icon = { Icon(providerIcon(ref.provider), providerLabel(ref.provider), Modifier.size(18.dp)) })
                    }
                }
            }
            if (f.canReindex) ReindexBar(f, actions.onReindex)
            Row(Modifier.fillMaxWidth().padding(horizontal = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                if (f.inSubFolder) IconButton(onClick = actions.onUp) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.pf_up)) }
                else Icon(providerIcon(f.provider), providerLabel(f.provider), Modifier.padding(start = Space.sm).size(18.dp),
                    tint = MaterialTheme.colorScheme.onSurfaceVariant)
                Text(f.path.ifEmpty { f.root }, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(horizontal = Space.sm))
            }
            LazyColumn(Modifier.fillMaxSize()) {
                when {
                    f.loading -> item("load") { Row(Modifier.fillMaxWidth().padding(Space.xl), horizontalArrangement = Arrangement.Center) { CircularProgressIndicator() } }
                    f.error != null -> item("err") { Text(f.error.orEmpty(), color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(Space.lg)) }
                    f.entries.isEmpty() -> item("empty") { Text(stringResource(Res.string.pf_empty_folder), Modifier.padding(Space.lg), style = MaterialTheme.typography.bodyMedium) }
                    else -> items(f.entries, key = { it.path }) { e -> FileRow(e) { actions.onOpen(e) } }
                }
            }
        }
    }
}

@Composable
private fun ReindexBar(f: ProjectFilesUi, onReindex: () -> Unit) {
    val st = f.reindex
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.lg, vertical = Space.sm)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(reindexLabel(st), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
            OutlinedButton(onClick = onReindex, enabled = !f.reindexStarting && st?.running != true) {
                if (f.reindexStarting || st?.running == true) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                else Icon(Icons.Rounded.Sync, null, Modifier.size(16.dp))
                Spacer(Modifier.width(Space.xs))
                Text(stringResource(Res.string.pf_reindex))
            }
        }
        if (st != null && st.skipped.isNotEmpty() && !st.running) {
            Text(pluralStringResource(Res.plurals.pf_reindex_skipped, st.skipped.size, st.skipped.size,
                st.skipped.take(3).joinToString(", ") { it.name }), style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun reindexLabel(st: ReindexStatus?): String = when (st?.status) {
    ReindexStatus.RUNNING -> stringResource(Res.string.pf_reindex_running)
    "done" -> stringResource(Res.string.pf_reindex_done, st.queued ?: 0, st.unchanged ?: 0)
    "error" -> stringResource(Res.string.pf_reindex_error, st.error.orEmpty())
    else -> stringResource(Res.string.pf_reindex_help)
}

@Composable
private fun FileRow(e: ProjectFileEntry, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = Space.lg, vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
        Icon(if (e.isDir) Icons.Rounded.FolderOpen else Icons.Rounded.Description, null, Modifier.size(22.dp),
            tint = if (e.isDir) MaterialTheme.colorScheme.secondary else MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.width(Space.md))
        Column(Modifier.weight(1f)) {
            Text(e.name, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
            val idx = e.index
            idx?.let { indexLabel(it) }?.let { label ->
                Text(label, style = MaterialTheme.typography.labelSmall, maxLines = 1,
                    color = if (idx.status == FileIndex.STALE) MaterialTheme.colorScheme.tertiary else MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        e.size?.takeIf { !e.isDir }?.let { Text(humanSize(it), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
    }
}

/** «indicizzato il 2026-10-06» / «da aggiornare» / «non indicizzato» (SPEC §21.9). */
@Composable
private fun indexLabel(i: FileIndex): String? = when (i.status) {
    FileIndex.INDEXED -> i.day?.let { stringResource(Res.string.pf_idx_indexed_on, it) } ?: stringResource(Res.string.pf_idx_indexed)
    FileIndex.STALE -> stringResource(Res.string.pf_idx_stale)
    FileIndex.NOT_INDEXED -> stringResource(Res.string.pf_idx_not_indexed)
    else -> null
}

fun humanSize(n: Long): String = when {
    n < 1024 -> "$n B"
    n < 1024 * 1024 -> "${n / 1024} KB"
    else -> {
        // one decimal, with the device language's separator (what `"%.1f".format` gave on Android; common code has no `format`)
        val tenths = (n / 1024.0 / 1024.0 * 10).roundToLong()
        val sep = if (Locale.current.language in COMMA_DECIMAL) "," else "."
        "${tenths / 10}$sep${tenths % 10} MB"
    }
}

private val COMMA_DECIMAL = setOf("it", "fr", "de", "es", "pt", "nl")

/** Text of a file (text or PDF) with «Apri in Nextcloud» when the server gives a link. */
@Composable
fun FilePreviewDialog(p: PreviewUi, onDismiss: () -> Unit) {
    val uri = LocalUriHandler.current
    val link = p.preview?.link
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(p.preview?.name?.ifBlank { null } ?: p.path.substringAfterLast('/'), maxLines = 2, overflow = TextOverflow.Ellipsis) },
        text = {
            Column(Modifier.heightIn(max = 460.dp).verticalScroll(rememberScrollState())) {
                when {
                    p.loading -> CircularProgressIndicator(Modifier.padding(Space.lg))
                    p.error != null -> Text(p.error.orEmpty(), color = MaterialTheme.colorScheme.error)
                    p.preview?.text != null -> {
                        if (p.preview.textSource == "rag") {
                            val day = p.preview.index?.day.orEmpty()
                            Text(stringResource(if (p.preview.index?.status == FileIndex.STALE) Res.string.pf_text_rag_stale else Res.string.pf_text_rag, day),
                                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.padding(bottom = Space.sm))
                        }
                        SelectionContainer { Text(p.preview.text.orEmpty(), style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace) }
                        if (p.preview.truncated) Text(stringResource(Res.string.pf_preview_truncated), style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.sm))
                    }
                    else -> Text(stringResource(Res.string.pf_preview_unavailable), style = MaterialTheme.typography.bodyMedium)
                }
            }
        },
        confirmButton = {
            if (link != null) TextButton(onClick = { runCatching { uri.openUri(link) } }) {
                Icon(Icons.AutoMirrored.Rounded.OpenInNew, null, Modifier.size(16.dp))
                Spacer(Modifier.width(Space.xs))
                Text(stringResource(Res.string.pf_open_in_nextcloud))
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.pf_close)) } },
    )
}

/** Files the answer used (SPEC §21.4), as chips under it. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun CitationChips(citations: List<Citation>, onOpen: (Citation) -> Unit) {
    if (citations.isEmpty()) return
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        citations.forEach { c ->
            ChatChip(c.label, selected = false, onClick = { onOpen(c) }, icon = Icons.Rounded.Description, height = 32.dp, fontSize = BrainFontSize.s12_5,
                modifier = Modifier.widthIn(max = 240.dp))
        }
    }
}

/** «Salva nella cartella del progetto»: where and under which name, to confirm. */
@Composable
fun SaveToProjectDialog(s: SaveUi, onFilename: (String) -> Unit, onConfirm: () -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.pf_save_title)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                if (s.loading) CircularProgressIndicator(Modifier.size(28.dp))
                else {
                    Text(stringResource(Res.string.pf_save_where, s.folder), style = MaterialTheme.typography.bodyMedium)
                    OutlinedTextField(s.filename, onFilename, singleLine = true, label = { Text(stringResource(Res.string.pf_save_filename)) },
                        modifier = Modifier.fillMaxWidth())
                    if (s.exists) Text(stringResource(Res.string.pf_save_exists), style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.tertiary)
                    s.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onConfirm, enabled = !s.loading && !s.saving && s.filename.isNotBlank()) { Text(stringResource(Res.string.pf_save_confirm)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}
