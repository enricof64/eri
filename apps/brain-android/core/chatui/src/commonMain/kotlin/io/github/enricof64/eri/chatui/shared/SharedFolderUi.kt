// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.shared

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.shared_accept
import io.github.enricof64.eri.chatui.resources.shared_banner
import io.github.enricof64.eri.chatui.resources.shared_chip
import io.github.enricof64.eri.chatui.resources.shared_decline
import io.github.enricof64.eri.chatui.resources.shared_full
import io.github.enricof64.eri.chatui.resources.shared_intro
import io.github.enricof64.eri.chatui.resources.shared_invitation_role
import io.github.enricof64.eri.chatui.resources.shared_invitation_title
import io.github.enricof64.eri.chatui.resources.shared_invite_hint
import io.github.enricof64.eri.chatui.resources.shared_invite_send
import io.github.enricof64.eri.chatui.resources.shared_leave
import io.github.enricof64.eri.chatui.resources.shared_menu_share
import io.github.enricof64.eri.chatui.resources.shared_owner_label
import io.github.enricof64.eri.chatui.resources.shared_pending
import io.github.enricof64.eri.chatui.resources.shared_people_none
import io.github.enricof64.eri.chatui.resources.shared_people_no_match
import io.github.enricof64.eri.chatui.resources.shared_people_search
import io.github.enricof64.eri.chatui.resources.shared_remove
import io.github.enricof64.eri.chatui.resources.shared_role_viewer
import io.github.enricof64.eri.chatui.resources.shared_role_writer
import io.github.enricof64.eri.chatui.resources.shared_title
import io.github.enricof64.eri.shared.history.FolderShares
import io.github.enricof64.eri.shared.history.InvitablePerson
import io.github.enricof64.eri.shared.history.SharedInvitation
import io.github.enricof64.eri.shared.history.SharedMember
import io.github.enricof64.eri.shared.history.SharedRoles
import io.github.enricof64.eri.shared.history.matching
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

// Shared chat folders (SPEC §805). Stateless pieces so the redesigned Projects screens (another branch) can
// hook them in with one line each: the «Share…» entry of the page's ⋮ menu, the «Shared with …» chip under
// the title, and — in the conversation — the author of each message and the «visible to everyone» banner.
// The wiring (SharedFoldersApi calls, error mapping with [sharedErrorKey]) lives in the host that shows them.

/** The «Share…» entry of a folder's ⋮ menu. Show it only when `HistoryInfo.sharedFolders` and the caller owns the folder. */
@Composable
fun ShareMenuItem(onClick: () -> Unit) {
    DropdownMenuItem(text = { Text(stringResource(Res.string.shared_menu_share)) }, onClick = onClick)
}

/** «Shared with Bob, Carol» under the folder's title; tapping it opens the share sheet. */
@Composable
fun SharedWithChip(names: List<String>, onClick: () -> Unit, modifier: Modifier = Modifier) {
    if (names.isEmpty()) return
    val c = BrainTheme.colors
    Text(
        stringResource(Res.string.shared_chip, names.joinToString(", ")),
        style = BrainType.meta, color = c.t2,
        modifier = modifier.clip(CircleShape).background(c.s1).clickable(onClick = onClick)
            .padding(horizontal = Space.md, vertical = Space.xs),
    )
}

/** The warning above the composer of a chat in a shared folder (SPEC §805.5). */
@Composable
fun SharedChatBanner(modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Text(
        stringResource(Res.string.shared_banner), style = BrainType.meta, color = c.t2,
        modifier = modifier.fillMaxWidth().background(c.s1).padding(horizontal = Space.gutter, vertical = Space.sm),
    )
}

/** The name above a message written by somebody in a shared folder (null = nothing to show). */
@Composable
fun SharedAuthorLabel(author: String?, modifier: Modifier = Modifier) {
    if (author.isNullOrBlank()) return
    Text(author, style = BrainType.meta, color = BrainTheme.colors.t2, modifier = modifier.padding(bottom = Space.xs))
}

@Composable
private fun roleName(role: String) = stringResource(
    if (role == SharedRoles.VIEWER) Res.string.shared_role_viewer else Res.string.shared_role_writer)

/**
 * Members and invitations of one folder. The owner invites (picking a person from [people], searchable; with
 * `people == null` — the list could not be read — by typing the user name), changes a role or removes someone;
 * a member only sees the list and can leave. [error] is an already translated message of the host.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ShareFolderSheet(
    shares: FolderShares,
    myUserId: String,
    error: String?,
    /** The people the owner can invite; null = the list is unavailable, the sheet asks for a typed user name. */
    people: List<InvitablePerson>? = null,
    /** True until the host has answered about [people] (neither a list nor a failure yet). */
    peopleLoading: Boolean = false,
    onInvite: (userId: String, role: String) -> Unit,
    onRole: (SharedMember, String) -> Unit,
    onRemove: (SharedMember) -> Unit,
    onDismiss: () -> Unit,
) {
    val c = BrainTheme.colors
    ModalBottomSheet(onDismissRequest = onDismiss, containerColor = c.s1) {
        Column(Modifier.padding(horizontal = Space.gutter, vertical = Space.md), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            Text(stringResource(Res.string.shared_title), style = BrainType.cardTitle, color = c.t1)
            Text(stringResource(Res.string.shared_intro), style = BrainType.meta, color = c.t2)
            Text(stringResource(Res.string.shared_owner_label, shares.owner.label), style = BrainType.body, color = c.t1)
            shares.members.forEach { m ->
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(m.label, style = BrainType.body, color = c.t1)
                        Text(
                            if (m.pending) stringResource(Res.string.shared_pending) + " · " + roleName(m.role) else roleName(m.role),
                            style = BrainType.meta, color = c.t2,
                        )
                    }
                    if (shares.isOwner) {
                        TextButton(onClick = {
                            onRole(m, if (m.role == SharedRoles.VIEWER) SharedRoles.WRITER else SharedRoles.VIEWER)
                        }) { Text(roleName(if (m.role == SharedRoles.VIEWER) SharedRoles.WRITER else SharedRoles.VIEWER)) }
                        TextButton(onClick = { onRemove(m) }) { Text(stringResource(Res.string.shared_remove)) }
                    } else if (m.userId == myUserId) {
                        TextButton(onClick = { onRemove(m) }) { Text(stringResource(Res.string.shared_leave)) }
                    }
                }
            }
            if (shares.isOwner) {
                if (shares.hasRoom()) {
                    var who by remember { mutableStateOf("") }
                    var role by remember { mutableStateOf(SharedRoles.WRITER) }
                    if (people != null) {
                        PersonPicker(people, who) { who = it }
                    } else if (!peopleLoading) {
                        OutlinedTextField(who, { who = it }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                            label = { Text(stringResource(Res.string.shared_invite_hint)) })
                    }
                    if (people != null || !peopleLoading) Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalAlignment = Alignment.CenterVertically) {
                        SharedRoles.assignable.forEach { r ->
                            TextButton(onClick = { role = r }) {
                                Text(roleName(r), color = if (role == r) c.t1 else c.t2)
                            }
                        }
                        Button(onClick = { onInvite(who.trim().lowercase(), role); who = "" }, enabled = who.isNotBlank()) {
                            Text(stringResource(Res.string.shared_invite_send))
                        }
                    }
                } else {
                    Text(stringResource(Res.string.shared_full), style = BrainType.meta, color = c.t2)
                }
            }
            if (error != null) Text(error, style = BrainType.meta, color = c.rose)
        }
    }
}

/**
 * The searchable list of people to invite: the search field filters as you type, a tap selects a row ([selected]
 * is the chosen user name, "" = nobody; tapping it again clears it). Each row shows the display name and user name.
 */
@Composable
internal fun PersonPicker(people: List<InvitablePerson>, selected: String, onSelect: (String) -> Unit) {
    val c = BrainTheme.colors
    var query by remember { mutableStateOf("") }
    if (people.isEmpty()) {
        Text(stringResource(Res.string.shared_people_none), style = BrainType.meta, color = c.t2)
        return
    }
    OutlinedTextField(query, { query = it }, singleLine = true, modifier = Modifier.fillMaxWidth(),
        label = { Text(stringResource(Res.string.shared_people_search)) })
    val shown = people.matching(query)
    if (shown.isEmpty()) {
        Text(stringResource(Res.string.shared_people_no_match), style = BrainType.meta, color = c.t2)
        return
    }
    Column(Modifier.fillMaxWidth().heightIn(max = 240.dp).verticalScroll(rememberScrollState())) {
        shown.forEach { person ->
            val on = person.userId == selected
            Column(
                Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.iconTile))
                    .background(if (on) c.s2 else c.s1)
                    .clickable { onSelect(if (on) "" else person.userId) }
                    .padding(horizontal = Space.md, vertical = Space.sm),
            ) {
                Text(person.label, style = BrainType.body, color = c.t1)
                Text(person.userId, style = BrainType.meta, color = c.t2)
            }
        }
    }
}

/** An invitation waiting for an answer (list of invitations, or a card in the chat list). */
@Composable
fun SharedInvitationCard(
    invitation: SharedInvitation,
    onAccept: () -> Unit,
    onDecline: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    Column(
        modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.field)).background(c.s1).padding(Space.lg),
        verticalArrangement = Arrangement.spacedBy(Space.sm),
    ) {
        Text(stringResource(Res.string.shared_invitation_title, invitation.inviter, invitation.folderName),
            style = BrainType.body, color = c.t1)
        Text(stringResource(Res.string.shared_invitation_role, roleName(invitation.role)), style = BrainType.meta, color = c.t2)
        Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            Button(onClick = onAccept) { Text(stringResource(Res.string.shared_accept)) }
            TextButton(onClick = onDecline) { Text(stringResource(Res.string.shared_decline)) }
        }
    }
}

/** Which message the host shows for a server error code of the sharing routes. */
fun sharedErrorKey(code: String): String = when (code) {
    "shared.no_common_scope" -> "no_group"
    "shared.limit" -> "full"
    else -> "generic"
}
