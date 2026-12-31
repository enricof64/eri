// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.heading
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.People
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.DevicesController
import io.github.enricof64.eri.files.FilesAction
import io.github.enricof64.eri.files.FilesGate
import io.github.enricof64.eri.files.Invitation
import io.github.enricof64.eri.files.InvitationsController
import io.github.enricof64.eri.files.SpaceRole
import io.github.enricof64.eri.filesui.resources.*
import io.github.enricof64.eri.ui.components.FileBrowserBackHandler
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/** True once the server has said it has offers and devices (schema v8). Asked once per screen. */
@Composable
internal fun rememberHasInvitations(env: FilesEnv): Boolean {
    val learned by produceState(false, env) { env.backend.refreshCapabilities(); value = true }
    return learned && FilesGate.allowed(FilesAction.VIEW_INVITATIONS, env.backend.capabilities, SpaceRole.READ)
}

/** The two doors at the top of "Shared": the inbox with the number of offers waiting, and the person's devices. Nothing is drawn without the server's routes. */
@Composable
internal fun InvitationsDoors(env: FilesEnv, openInbox: () -> Unit, openDevices: () -> Unit) {
    if (!rememberHasInvitations(env)) return
    val waiting by produceState(0, env) { value = runCatching { env.backend.invitations().received.count { it.status == "pending" } }.getOrDefault(0) }
    Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(openInbox) { Text(if (waiting > 0) stringResource(Res.string.invitations_open_n, waiting) else stringResource(Res.string.invitations_open)) }
        TextButton(openDevices) { Text(stringResource(Res.string.devices_open)) }
    }
}

@Composable
internal fun InvitationsScreen(env: FilesEnv, close: () -> Unit) {
    FileBrowserBackHandler(true, close)
    val ctl = remember(env) { InvitationsController(env.backend) }
    val ui by ctl.state.collectAsState()
    val scope = rememberCoroutineScope()
    LaunchedEffect(ctl) { ctl.refresh() }
    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(Modifier.fillMaxSize().screenInsets()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(close) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(Res.string.back)) }
                Text(stringResource(Res.string.invitations_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
            }
            if (ui.loading) LinearProgressIndicator(Modifier.fillMaxWidth())
            ui.error?.let { ErrorBox(it) { scope.launch { ctl.refresh() } } }
            ui.answered?.let { a ->
                Text(
                    stringResource(if (ui.accepted) Res.string.invitations_accepted else Res.string.invitations_declined, a.name),
                    Modifier.padding(horizontal = 16.dp, vertical = 8.dp), color = MaterialTheme.colorScheme.primary,
                )
            }
            LazyColumn(Modifier.fillMaxSize()) {
                if (!ui.loading && ui.received.isEmpty()) item { Text(stringResource(Res.string.invitations_none), Modifier.padding(16.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) }
                items(ui.received, key = { "r-" + it.id }) { i -> ReceivedRow(i, i.id in ui.busy, { scope.launch { ctl.accept(i.id) } }, { scope.launch { ctl.decline(i.id) } }) }
                val mine = ui.sent.filter { it.status == "pending" }
                if (mine.isNotEmpty()) item { Text(stringResource(Res.string.invitations_sent), Modifier.padding(16.dp), style = MaterialTheme.typography.titleSmall) }
                items(mine, key = { "s-" + it.id }) { i ->
                    ListItem(
                        headlineContent = { Text(i.name) },
                        supportingContent = { Text(stringResource(Res.string.invitations_waiting_for, i.member, inviteRole(i))) },
                        leadingContent = { Icon(if (i.isFolder) Icons.Default.Folder else Icons.Default.People, null) },
                        trailingContent = { TextButton({ scope.launch { ctl.withdraw(i.id) } }) { Text(stringResource(Res.string.invitations_withdraw)) } },
                    )
                }
            }
        }
    }
}

@Composable
private fun inviteRole(i: Invitation) = stringResource(if (i.spaceRole == SpaceRole.WRITE) Res.string.role_write else Res.string.role_read)

@Composable
private fun ReceivedRow(i: Invitation, busy: Boolean, accept: () -> Unit, decline: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Icon(if (i.isFolder) Icons.Default.Folder else Icons.Default.People, null)
            Column(Modifier.weight(1f)) {
                Text(i.name, style = MaterialTheme.typography.titleSmall)
                Text(stringResource(Res.string.invitations_from, i.from, inviteRole(i)), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(accept, enabled = !busy) { Text(stringResource(Res.string.invitations_accept)) }
            OutlinedButton(decline, enabled = !busy) { Text(stringResource(Res.string.invitations_decline)) }
        }
    }
}

@Composable
internal fun DevicesScreen(env: FilesEnv, close: () -> Unit) {
    FileBrowserBackHandler(true, close)
    val ctl = remember(env) { DevicesController(env.backend) }
    val ui by ctl.state.collectAsState()
    val scope = rememberCoroutineScope()
    LaunchedEffect(ctl) { ctl.refresh() }
    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(Modifier.fillMaxSize().screenInsets()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(close) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(Res.string.back)) }
                Text(stringResource(Res.string.devices_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
            }
            Text(stringResource(Res.string.devices_note), Modifier.padding(16.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Text(stringResource(Res.string.devices_eri_note), Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (ui.loading) LinearProgressIndicator(Modifier.fillMaxWidth())
            ui.error?.let { ErrorBox(it) { scope.launch { ctl.refresh() } } }
            LazyColumn(Modifier.fillMaxSize()) {
                if (!ui.loading && ui.devices.isEmpty()) item { Text(stringResource(Res.string.devices_none), Modifier.padding(16.dp)) }
                items(ui.devices, key = { it.id }) { d ->
                    ListItem(
                        headlineContent = { Text(d.name) },
                        supportingContent = { if (d.readonly) Text(stringResource(Res.string.devices_readonly)) },
                        trailingContent = { TextButton({ scope.launch { ctl.revoke(d.id) } }) { Text(stringResource(Res.string.devices_revoke)) } },
                    )
                }
            }
        }
    }
}
