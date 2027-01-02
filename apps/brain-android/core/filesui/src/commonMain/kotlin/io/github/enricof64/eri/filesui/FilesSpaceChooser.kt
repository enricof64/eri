// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Business
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.FolderSpecial
import androidx.compose.material.icons.rounded.Group
import androidx.compose.material.icons.rounded.Inbox
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.ListItem
import androidx.compose.material3.ListItemDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.SpaceChoice
import io.github.enricof64.eri.files.SpaceChoices
import io.github.enricof64.eri.files.SpaceGroup
import io.github.enricof64.eri.files.SpaceIcon
import io.github.enricof64.eri.files.SpaceNote
import io.github.enricof64.eri.filesui.resources.*
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

private fun SpaceIcon.vector(): ImageVector = when (this) {
    SpaceIcon.INBOX -> Icons.Rounded.Inbox
    SpaceIcon.PERSONAL -> Icons.Rounded.Person
    SpaceIcon.FAMILY -> Icons.Rounded.Group
    SpaceIcon.WORK -> Icons.Rounded.Business
    SpaceIcon.PROJECT -> Icons.Rounded.FolderSpecial
}

@Composable
private fun groupTitle(g: SpaceGroup) = stringResource(when (g) {
    SpaceGroup.SUGGESTED -> Res.string.space_group_suggested
    SpaceGroup.MINE -> Res.string.space_group_mine
    SpaceGroup.FAMILY -> Res.string.space_group_family
    SpaceGroup.PROJECTS -> Res.string.space_group_projects
})

@Composable
private fun noteText(c: SpaceChoice) = when (c.note) {
    SpaceNote.INBOX -> stringResource(Res.string.space_note_inbox)
    SpaceNote.LAST_USED -> stringResource(Res.string.add_last_used)
    SpaceNote.YOURS -> stringResource(Res.string.space_note_yours)
    SpaceNote.FAMILY -> stringResource(Res.string.space_note_family)
    SpaceNote.OWNER -> if (c.owner.isEmpty()) stringResource(Res.string.space_note_shared) else stringResource(Res.string.space_note_owner, SpaceChoices.readableName(c.owner))
    SpaceNote.READ_ONLY -> stringResource(Res.string.role_read)
}

/**
 * The list of spaces with groups, icons, a readable name and a note per row, 56 dp or taller, a search field above [SpaceChoices.SEARCH_FROM]
 * spaces. [selected] marks one row (also for screen readers, not by colour alone). One component for the add flow, Move to and Save to Files.
 */
@Composable
internal fun SpaceChoiceList(
    spaces: List<Space>, last: String?, inbox: Boolean, selected: String?, onPick: (SpaceChoice) -> Unit, modifier: Modifier = Modifier,
    /** When set, the caller owns the search field: none is drawn here and this text filters the rows. */
    externalQuery: String? = null,
    /** More rows after the spaces (the folders a search found). */
    extra: (androidx.compose.foundation.lazy.LazyListScope.() -> Unit)? = null,
) {
    var inner by remember { mutableStateOf("") }
    val query = externalQuery ?: inner
    val inboxTitle = stringResource(Res.string.sort_title)
    val rows = remember(spaces, last, inbox, query, inboxTitle) { SpaceChoices.build(spaces, last, inbox, query, inboxTitle) }
    Column(modifier) {
        if (externalQuery == null && spaces.size > SpaceChoices.SEARCH_FROM) OutlinedTextField(
            query, { inner = it }, singleLine = true, leadingIcon = { Icon(Icons.Rounded.Search, null) },
            label = { Text(stringResource(Res.string.space_search)) },
            modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp),
        )
        LazyColumn(Modifier.fillMaxWidth()) {
            var shown: SpaceGroup? = null
            for (c in rows) {
                val header = c.group.takeIf { it != shown && query.isBlank() }
                shown = c.group
                if (header != null) item(key = "h-$header") {
                    Text(groupTitle(header), style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(start = 16.dp, top = 12.dp, bottom = 4.dp).semantics { heading() })
                }
                item(key = c.key) { SpaceChoiceRow(c, c.key == selected) { onPick(c) } }
            }
            extra?.invoke(this)
            if (rows.isEmpty() && extra == null) item { Text(stringResource(Res.string.picker_no_writable), Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) }
        }
    }
}

@Composable
private fun SpaceChoiceRow(c: SpaceChoice, selected: Boolean, onClick: () -> Unit) {
    ListItem(
        headlineContent = { Text(c.title, style = MaterialTheme.typography.titleMedium) },
        supportingContent = { Text(noteText(c)) },
        leadingContent = { Icon(c.icon.vector(), null, tint = if (c.isInbox) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant) },
        trailingContent = if (selected) ({ Icon(Icons.Rounded.CheckCircle, stringResource(Res.string.space_selected), tint = MaterialTheme.colorScheme.primary) }) else null,
        colors = if (selected) ListItemDefaults.colors(containerColor = MaterialTheme.colorScheme.secondaryContainer) else ListItemDefaults.colors(),
        modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp).semantics { this.selected = selected }.clickable(onClick = onClick),
    )
}

/** The sheet's content: title, hint, the list, one clear action. [quick] preselects To sort (a scan or a quick upload). */
@Composable
internal fun SpaceChooserSheetContent(spaces: List<Space>, last: String?, inbox: Boolean, quick: Boolean, onChoose: (SpaceChoice) -> Unit, onCancel: () -> Unit) {
    val inboxTitle = stringResource(Res.string.sort_title)
    val all = remember(spaces, last, inbox, inboxTitle) { SpaceChoices.build(spaces, last, inbox, "", inboxTitle) }
    var selected by remember(all) { mutableStateOf(SpaceChoices.defaultKey(all, quick, last)) }
    Column(Modifier.fillMaxWidth().padding(bottom = 16.dp)) {
        Text(stringResource(Res.string.add_pick_space), style = BrainType.topBarTitle, modifier = Modifier.padding(horizontal = 16.dp).semantics { heading() })
        SpaceChoiceList(spaces, last, inbox, selected, { selected = it.key }, Modifier.weight(1f, fill = false).heightIn(max = 420.dp))
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), horizontalArrangement = Arrangement.End) {
            TextButton(onCancel, Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.dialog_cancel)) }
            Button({ all.firstOrNull { it.key == selected }?.let(onChoose) }, Modifier.heightIn(min = 48.dp).padding(start = 8.dp), enabled = selected != null) { Text(stringResource(Res.string.space_continue)) }
        }
    }
}
