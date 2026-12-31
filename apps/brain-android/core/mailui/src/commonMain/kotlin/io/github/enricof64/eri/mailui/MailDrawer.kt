// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.ui.semantics.heading
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.Archive
import androidx.compose.material.icons.automirrored.rounded.Label
import androidx.compose.material.icons.rounded.BookmarkBorder
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Drafts
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Inbox
import androidx.compose.material.icons.rounded.MarkEmailUnread
import androidx.compose.material.icons.rounded.Report
import androidx.compose.material.icons.rounded.Reply
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.AllInbox
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.ConversationItem
import io.github.enricof64.eri.mail.ExtrasState
import io.github.enricof64.eri.mail.FolderInfo
import io.github.enricof64.eri.mail.MailLabels
import io.github.enricof64.eri.mail.SavedSearch
import io.github.enricof64.eri.mail.FolderTree
import io.github.enricof64.eri.mail.InboxState
import io.github.enricof64.eri.mail.MailSelection
import io.github.enricof64.eri.mail.MailboxInfo
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * The drawer: the person's own accounts first (each opens its folders), the smart views, and at the bottom a separate section for the
 * mailboxes of their AI agents (read only). Used as the modal drawer on a phone and as the permanent side panel when there is room.
 */
@Composable
internal fun MailDrawer(
    state: InboxState, onSelect: (MailSelection) -> Unit, onSettings: () -> Unit, modifier: Modifier = Modifier,
    extras: ExtrasState = ExtrasState(), onSavedSearch: (SavedSearch) -> Unit = {}, onManageSaved: (SavedSearch) -> Unit = {},
    nowMs: () -> Long = { 0L },
) {
    val colors = BrainTheme.colors
    Column(modifier.fillMaxHeight().background(colors.bg).verticalScroll(rememberScrollState()).padding(vertical = Space.md)) {
        Row(Modifier.fillMaxWidth().padding(start = Space.margin, end = Space.xs), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.app_title), style = BrainType.screenTitle, color = colors.t1, modifier = Modifier.weight(1f))
            IconButton(onClick = onSettings) { Icon(Icons.Rounded.Settings, stringResource(Res.string.action_settings), tint = colors.t1) }
        }
        val sel = state.selection
        // the unread badge of an account is its Inbox's count, known once its folders were read (the screen reads them for every account)
        val inboxUnread = { id: String -> state.folders[id]?.firstOrNull { it.role == "inbox" }?.unread }
        val allUnread = state.persons.mapNotNull { inboxUnread(it.id) }.sum()
        DrawerRow(Icons.Rounded.AllInbox, stringResource(Res.string.drawer_all_accounts), sel == MailSelection.AllAccounts, allUnread) { onSelect(MailSelection.AllAccounts) }

        SectionLabel(stringResource(Res.string.drawer_views))
        for ((view, icon, label) in listOf(
            Triple(MailSelection.Smart.STARRED, Icons.Rounded.Star, Res.string.filter_starred),
            Triple(MailSelection.Smart.TO_READ, Icons.Rounded.MarkEmailUnread, Res.string.filter_unread),
            Triple(MailSelection.Smart.TO_REPLY, Icons.Rounded.Reply, Res.string.filter_needs_reply),
        )) DrawerRow(icon, stringResource(label), sel == MailSelection.SmartView(view), null) { onSelect(MailSelection.SmartView(view)) }

        if (extras.savedOn && extras.saved.isNotEmpty()) {
            SectionLabel(stringResource(Res.string.ss_section))
            extras.saved.forEach { s ->
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.weight(1f)) { DrawerRow(Icons.Rounded.BookmarkBorder, s.name, false, null) { onSavedSearch(s) } }
                    IconButton(onClick = { onManageSaved(s) }) { Icon(Icons.Rounded.MoreVert, stringResource(Res.string.ss_manage), tint = BrainTheme.colors.t2) }
                }
            }
        }

        SectionLabel(stringResource(Res.string.drawer_accounts))
        state.persons.forEach { box -> AccountBlock(box, state, onSelect, inboxUnread(box.id)) }

        if (state.agents.isNotEmpty()) {
            Box(Modifier.padding(horizontal = Space.margin, vertical = Space.md).fillMaxWidth().defaultMinSize(minHeight = 1.dp).background(colors.line))
            SectionLabel(stringResource(Res.string.drawer_agents))
            Text(stringResource(Res.string.drawer_agents_hint), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(horizontal = Space.margin))
            state.agents.forEach { box ->
                val on = sel is MailSelection.Folder && sel.mailbox == box.id
                DrawerRow(null, box.label.ifBlank { box.address }, on, null, avatar = box.label.ifBlank { box.address }, sub = box.addresses.filter { it != box.label }.joinToString(" · ").ifBlank { null }) { onSelect(MailSelection.Folder(box.id)) }
            }
        }
        // the list above is the server's, read again now and then: say how fresh it is
        if (state.mailboxesAt != 0L) {
            val min = ((nowMs() - state.mailboxesAt) / 60_000L).toInt().coerceAtLeast(0)
            Text(if (min < 1) stringResource(Res.string.drawer_updated_now) else stringResource(Res.string.drawer_updated_min, min),
                style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(horizontal = Space.margin, vertical = Space.md))
        }
    }
}

@Composable
private fun AccountBlock(box: MailboxInfo, state: InboxState, onSelect: (MailSelection) -> Unit, unread: Int?) {
    val sel = state.selection
    val mine = sel is MailSelection.Folder && sel.mailbox == box.id
    val folders = state.folders[box.id].orEmpty()
    var collapsed by rememberSaveable(box.id) { mutableStateOf(setOf<String>()) }
    DrawerRow(null, box.label.ifBlank { box.address }, mine && (sel as MailSelection.Folder).folder == ConversationItem.INBOX && folders.isEmpty(), if (mine) null else unread, avatar = box.label.ifBlank { box.address }, sub = box.address) {
        onSelect(MailSelection.Folder(box.id))
    }
    if (mine) {
        if (folders.isEmpty()) Text(stringResource(Res.string.folders_offline), style = BrainType.meta, color = BrainTheme.colors.t3, modifier = Modifier.padding(start = 64.dp, bottom = Space.xs))
        val labels = MailLabels.userLabels(folders)
        FolderTree.build(folders.filter { !MailLabels.isUserLabel(it) }, collapsed).forEach { n ->
            val on = (sel as MailSelection.Folder).folder == n.folder.id
            // the Inbox is the offline list, whatever id the provider gives it
            val target = if (n.folder.role == "inbox") ConversationItem.INBOX else n.folder.id
            FolderRow(n.folder, n.label, n.depth, on || n.folder.role == "inbox" && (sel as MailSelection.Folder).folder == ConversationItem.INBOX, n.hasChildren, n.path in collapsed,
                onToggle = { collapsed = if (n.path in collapsed) collapsed - n.path else collapsed + n.path }) { onSelect(MailSelection.Folder(box.id, target)) }
        }
        // the person's own labels (Gmail): a second list, each one opens the conversations that carry it
        if (labels.isNotEmpty()) {
            Text(stringResource(Res.string.lbl_section), style = BrainType.label, color = BrainTheme.colors.t3, modifier = Modifier.padding(start = 64.dp, top = Space.xs, bottom = 2.dp))
            labels.forEach { l ->
                FolderRow(l, l.name.ifBlank { l.id }, 0, (sel as MailSelection.Folder).folder == l.id, false, false, onToggle = {}, icon = Icons.AutoMirrored.Rounded.Label) { onSelect(MailSelection.Folder(box.id, l.id)) }
            }
        }
    }
}

@Composable
private fun SectionLabel(text: String) {
    Text(text, style = BrainType.label, color = BrainTheme.colors.t3, modifier = Modifier.padding(start = Space.margin, top = Space.lg, bottom = Space.xs).semantics { heading() })
}

/** A 48 dp tall target: a big, calm row (icon or avatar, a name, an optional count). */
@Composable
private fun DrawerRow(icon: ImageVector?, label: String, selected: Boolean, count: Int?, avatar: String? = null, sub: String? = null, onClick: () -> Unit) {
    val colors = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().padding(horizontal = Space.sm).clip(RoundedCornerShape(Radii.pill)).background(if (selected) colors.s3 else colors.bg)
            .clickable(role = Role.Button, onClick = onClick).semantics { this.selected = selected }.defaultMinSize(minHeight = 48.dp).padding(horizontal = Space.md, vertical = Space.xs),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.md),
    ) {
        if (avatar != null) Box(Modifier.size(32.dp).clip(CircleShape).background(colors.s3), contentAlignment = Alignment.Center) {
            Text(MailFormat.initial(avatar), style = BrainType.label, color = colors.t1)
        } else if (icon != null) Icon(icon, null, tint = colors.t1, modifier = Modifier.size(24.dp))
        Column(Modifier.weight(1f)) {
            Text(label, style = BrainType.body.copy(fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal), color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (sub != null) Text(sub, style = BrainType.meta, color = colors.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
        if (count != null && count > 0) Text(count.toString(), style = BrainType.label, color = colors.t2)
    }
}

@Composable
private fun FolderRow(f: FolderInfo, label: String, depth: Int, selected: Boolean, hasChildren: Boolean, collapsed: Boolean, onToggle: () -> Unit, icon: ImageVector? = null, onClick: () -> Unit) {
    val colors = BrainTheme.colors
    val icon = icon ?: when (f.role) {
        "inbox" -> Icons.Rounded.Inbox; "drafts" -> Icons.Rounded.Drafts; "sent" -> Icons.AutoMirrored.Rounded.Send
        "archive" -> Icons.Rounded.Archive; "spam" -> Icons.Rounded.Report; "trash" -> Icons.Rounded.Delete; else -> Icons.Rounded.Folder
    }
    val name = when (f.role) {
        "inbox" -> stringResource(Res.string.folder_inbox); "drafts" -> stringResource(Res.string.folder_drafts); "sent" -> stringResource(Res.string.folder_sent)
        "archive" -> stringResource(Res.string.folder_archive); "spam" -> stringResource(Res.string.folder_spam); "trash" -> stringResource(Res.string.folder_trash); else -> label
    }
    val count = if (f.role == "drafts" || f.role == "sent" || f.role == "trash") 0 else f.unread
    Row(
        Modifier.fillMaxWidth().padding(start = Space.sm + 16.dp * depth + 24.dp, end = Space.sm).clip(RoundedCornerShape(Radii.pill)).background(if (selected) colors.s3 else colors.bg)
            .clickable(role = Role.Button, onClick = onClick).semantics { this.selected = selected }.defaultMinSize(minHeight = 44.dp).padding(start = Space.md, end = Space.xs),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.md),
    ) {
        Icon(icon, null, tint = colors.t2, modifier = Modifier.size(20.dp))
        Text(name, style = BrainType.bodySmall.copy(fontWeight = if (selected || count > 0) FontWeight.SemiBold else FontWeight.Normal), color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        if (count > 0) Text(count.toString(), style = BrainType.label, color = colors.t2)
        if (hasChildren) IconButton(onClick = onToggle) {
            Icon(if (collapsed) Icons.Rounded.ExpandMore else Icons.Rounded.ExpandLess, stringResource(if (collapsed) Res.string.folder_expand else Res.string.folder_collapse), tint = colors.t2)
        }
    }
}
