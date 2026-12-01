// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.forwardTargets
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** «Inoltra a…»: the chat list of ERI Messaggi in pick mode — a searchable dialog over the same
 * [rooms] the chat list shows (archived ones left out, see [forwardTargets]). Picking a row calls
 * [onPick] and the caller sends the text through the room's normal send path. */
@Composable
internal fun ForwardDialog(
    rooms: List<ChatRoom>, avatars: AvatarLoader?, onPick: (ChatRoom) -> Unit, onDismiss: () -> Unit,
    /** A target that cannot take anything of what is being forwarded: shown dimmed with the reason, not pickable. */
    isBlocked: (ChatRoom) -> Boolean = { false },
) {
    val c = BrainTheme.colors
    var query by rememberSaveable { mutableStateOf("") }
    val targets = remember(rooms, query) { forwardTargets(rooms, query) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.forward_title)) },
        text = {
            Column {
                OutlinedTextField(
                    value = query, onValueChange = { query = it }, singleLine = true,
                    placeholder = { Text(stringResource(Res.string.forward_search_hint)) },
                    modifier = Modifier.fillMaxWidth(),
                )
                if (targets.isEmpty()) {
                    Text(stringResource(Res.string.forward_none), color = c.t3, style = BrainType.body, modifier = Modifier.padding(top = 12.dp))
                } else {
                    LazyColumn(Modifier.heightIn(max = 360.dp).padding(top = 8.dp)) {
                        items(targets, key = { it.roomId }) { room ->
                            val blocked = isBlocked(room)
                            Row(
                                Modifier.fillMaxWidth().clickable(enabled = !blocked) { onPick(room) }.padding(vertical = 8.dp).alpha(if (blocked) 0.45f else 1f),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(12.dp),
                            ) {
                                if (avatars != null) {
                                    ChatAvatar(displayName = room.displayName, avatarMxc = room.avatarMxc, phoneCandidate = room.contactPhoneCandidate, avatars = avatars, size = 36.dp)
                                }
                                Column {
                                    Text(room.displayName, color = c.t1, style = BrainType.body, maxLines = 1)
                                    if (blocked) Text(stringResource(Res.string.forward_blocked), color = c.t3, style = BrainType.meta)
                                }
                            }
                        }
                    }
                }
            }
        },
        confirmButton = {},
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}
