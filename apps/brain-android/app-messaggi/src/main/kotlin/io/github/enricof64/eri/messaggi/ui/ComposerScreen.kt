package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.ArrowDropDown
import androidx.compose.material.icons.rounded.Send
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.domain.ComposerChannel
import io.github.enricof64.eri.messaggi.domain.ComposerContact
import io.github.enricof64.eri.ui.components.Avatar
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/**
 * "Nuovo messaggio" (Obj 1), Google-Messages-style layout, replacing the old radio-button
 * dialog: a live "A:" search over the Android address book, a "Con:" chip always visible for
 * the sending channel (a WhatsApp number, the shared SMS/RCS bridge entry, or Obj 2's native-SMS
 * bypass), a "Invia a +…" row whenever what was typed looks like a number even with no contact
 * match, and the filtered contact list underneath.
 *
 * [onResult] is called once Enrico actually confirms a destination (tap a contact row, or the
 * "Invia a…" row) — see [ComposerResult] for what happens next; this screen itself never
 * navigates anywhere.
 */
@Composable
fun ComposerScreen(
    ui: ComposerUi,
    onQueryChange: (String) -> Unit,
    onSelectChannel: (ComposerChannel) -> Unit,
    onConfirm: (identifier: String) -> Unit,
    resolvedNumberFor: (String) -> String?,
    filteredContacts: List<ComposerContact>,
    onBack: () -> Unit,
) {
    val c = BrainTheme.colors
    var channelMenuOpen by remember { mutableStateOf(false) }
    val selectedChannel = ui.channels.firstOrNull { it.id == ui.selectedChannelId }
    val resolvedQuery = resolvedNumberFor(ui.query)

    Column(Modifier.fillMaxSize().background(c.bg)) {
        Row(
            Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 8.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(onClick = onBack) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(R.string.back), tint = c.t1)
            }
            Text(stringResource(R.string.new_chat), style = MaterialTheme.typography.titleMedium, color = c.t1, modifier = Modifier.padding(start = 4.dp))
        }

        OutlinedTextField(
            value = ui.query, onValueChange = onQueryChange,
            singleLine = true,
            label = { Text(stringResource(R.string.composer_to_label)) },
            modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp),
        )

        Row(
            Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(stringResource(R.string.composer_with_label), color = c.t3, style = BrainType.meta, modifier = Modifier.padding(end = 6.dp))
            Box {
                Row(
                    Modifier.clip(RoundedCornerShape(16.dp)).background(c.s2)
                        .clickable(enabled = ui.channels.isNotEmpty()) { channelMenuOpen = true }
                        .padding(horizontal = 12.dp, vertical = 6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        selectedChannel?.label ?: stringResource(R.string.composer_no_channel),
                        color = c.t1, style = BrainType.meta, fontWeight = FontWeight.Medium,
                    )
                    if (ui.channels.isNotEmpty()) Icon(Icons.Rounded.ArrowDropDown, contentDescription = null, tint = c.t3)
                }
                DropdownMenu(expanded = channelMenuOpen, onDismissRequest = { channelMenuOpen = false }) {
                    ui.channels.forEach { channel ->
                        DropdownMenuItem(text = { Text(channel.label) }, onClick = { onSelectChannel(channel); channelMenuOpen = false })
                    }
                }
            }
        }

        if (ui.channels.isEmpty()) {
            Text(
                stringResource(R.string.new_chat_no_accounts), color = c.t3, style = BrainType.meta,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 8.dp),
            )
        }
        if (ui.status != null) {
            Text(
                ui.status, color = c.rose, style = BrainType.meta,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp),
            )
        }
        if (ui.sending) {
            Box(Modifier.fillMaxWidth().padding(vertical = 8.dp), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(color = c.aqua, modifier = Modifier.padding(4.dp))
            }
        }

        LazyColumn(Modifier.fillMaxSize()) {
            if (resolvedQuery != null) {
                item(key = "send-to-$resolvedQuery") {
                    SendToRow(resolvedQuery, enabled = selectedChannel != null && !ui.sending) { onConfirm(ui.query) }
                }
            }
            items(filteredContacts, key = { it.name + it.number }) { contact ->
                ContactRow(contact, enabled = selectedChannel != null && !ui.sending) { onConfirm(contact.number) }
            }
        }
    }
}

@Composable
private fun SendToRow(e164: String, enabled: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().clickable(enabled = enabled, onClick = onClick).padding(horizontal = 20.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Icon(Icons.Rounded.Send, contentDescription = null, tint = c.aqua)
        Text(stringResource(R.string.composer_send_to, e164), color = c.t1, style = BrainType.body)
    }
}

@Composable
private fun ContactRow(contact: ComposerContact, enabled: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().clickable(enabled = enabled, onClick = onClick).padding(horizontal = 20.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Avatar(initials = initialsOf(contact.name), size = 40.dp)
        Column {
            Text(contact.name, color = c.t1, style = BrainType.body, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(contact.number, color = c.t3, style = BrainType.meta, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}
