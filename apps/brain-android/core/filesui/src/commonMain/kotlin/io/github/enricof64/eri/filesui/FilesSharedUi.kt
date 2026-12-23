// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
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
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.AddressProblem
import io.github.enricof64.eri.files.ConnectionResult
import io.github.enricof64.eri.files.FilesAction
import io.github.enricof64.eri.files.FilesAddress
import io.github.enricof64.eri.files.FilesAddressController
import io.github.enricof64.eri.files.FilesGate
import io.github.enricof64.eri.files.FilesLoad
import io.github.enricof64.eri.files.SharedFolder
import io.github.enricof64.eri.files.SpaceRole
import io.github.enricof64.eri.filesui.resources.*
import io.github.enricof64.eri.ui.components.FileBrowserBackHandler
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/**
 * The folders other people shared with the person, below the shared spaces. Shown only when the server has the route
 * (`GET /v1/files/shared`, learned by [io.github.enricof64.eri.files.FilesBackend.refreshCapabilities]): without it nothing here is drawn.
 */
@Composable
internal fun SharedFoldersSection(env: FilesEnv, open: (SharedFolder) -> Unit) {
    // the capability is asked once per screen; the section appears when the answer is yes
    val learned by produceState(false, env) { env.backend.refreshCapabilities(); value = true }
    if (!learned || !FilesGate.allowed(FilesAction.VIEW_SHARED_FOLDERS, env.backend.capabilities, SpaceRole.READ)) return
    val load by produceState<FilesLoad<List<SharedFolder>>?>(null, env) { value = env.repo.shared() }
    Column(Modifier.fillMaxWidth()) {
        Text(stringResource(Res.string.shared_folders_title), Modifier.padding(start = 16.dp, top = 16.dp, end = 16.dp), style = MaterialTheme.typography.titleSmall)
        when (val l = load) {
            null -> LinearProgressIndicator(Modifier.fillMaxWidth().padding(16.dp))
            is FilesLoad.Failed -> ErrorBox(l.error, null)
            is FilesLoad.Ready -> {
                if (l.data.isEmpty()) Text(stringResource(Res.string.shared_folders_empty), Modifier.padding(16.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
                for (f in l.data) {
                    ListItem(
                        headlineContent = { Text(f.name) },
                        supportingContent = { Text(listOfNotNull(sharedRoleText(f.spaceRole), f.owner.takeIf { it.isNotEmpty() }?.let { stringResource(Res.string.shared_from, it) }).joinToString(" · ")) },
                        leadingContent = { Icon(Icons.Default.Folder, null) },
                        modifier = Modifier.clickable { open(f) },
                    )
                }
            }
        }
    }
}

@Composable
internal fun sharedRoleText(r: SpaceRole) = stringResource(if (r == SpaceRole.WRITE) Res.string.role_write else Res.string.role_read)

@Composable
internal fun connectionText(r: ConnectionResult): String = when (r) {
    is ConnectionResult.Ok -> stringResource(Res.string.server_ok, r.spaces)
    ConnectionResult.WrongHost -> stringResource(Res.string.server_wrong_host)
    ConnectionResult.TokenRejected -> stringResource(Res.string.server_token_rejected)
    ConnectionResult.Unreachable -> stringResource(Res.string.server_unreachable)
    is ConnectionResult.ServerError -> stringResource(Res.string.server_error, r.status)
    ConnectionResult.NoAddress -> stringResource(Res.string.server_no_address)
}

/** The "Files server" screen: set, test and clear the profile's own files address. Save is possible only after a files server accepted the token. */
@Composable
internal fun FilesServerScreen(env: FilesEnv, close: () -> Unit) {
    FileBrowserBackHandler(true, close)
    val store = env.address
    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(Modifier.fillMaxSize()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(close) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(Res.string.close)) }
                Text(stringResource(Res.string.server_title), style = MaterialTheme.typography.titleMedium)
            }
            if (store == null) {
                Text(stringResource(Res.string.server_no_address), Modifier.padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
                return@Column
            }
            val ctl = remember(store) { FilesAddressController(store) }
            val ui by ctl.state.collectAsState()
            val scope = rememberCoroutineScope()
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(stringResource(Res.string.server_intro), style = MaterialTheme.typography.bodyMedium)
                val bad = (ui.address as? FilesAddress.Invalid)?.problem
                OutlinedTextField(
                    ui.input, { ctl.edit(it) }, singleLine = true, isError = bad != null,
                    label = { Text(stringResource(Res.string.server_address)) },
                    supportingText = bad?.let { { Text(stringResource(if (it == AddressProblem.PLAIN_HTTP_OUTSIDE_LAN) Res.string.server_http_lan else Res.string.server_bad_address)) } },
                    modifier = Modifier.fillMaxWidth(),
                )
                Text(
                    ui.resolved?.let { stringResource(Res.string.server_used, it) } ?: stringResource(Res.string.server_none),
                    style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                OutlinedButton({ scope.launch { ctl.test() } }, enabled = !ui.testing && bad == null) { Text(stringResource(Res.string.server_test)) }
                if (ui.testing) { LinearProgressIndicator(Modifier.fillMaxWidth()); Text(stringResource(Res.string.server_testing)) }
                ui.result?.let { r ->
                    Text(connectionText(r), color = if (r is ConnectionResult.Ok) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error)
                }
                if (ui.address is FilesAddress.Valid) {
                    Button({ scope.launch { ctl.save() } }, enabled = ui.canSave) { Text(stringResource(Res.string.server_save)) }
                    // only for "could not be asked now": a wrong host or a refused token is never saved
                    if (ui.canSaveUntested) TextButton({ scope.launch { ctl.save(untested = true) } }) { Text(stringResource(Res.string.server_save_untested)) }
                }
                if (ctl.hasOwn) {
                    TextButton({ scope.launch { ctl.clear() } }) { Text(stringResource(Res.string.server_clear)) }
                }
                if (ui.saved) Text(stringResource(Res.string.server_saved), color = MaterialTheme.colorScheme.primary)
            }
        }
    }
}
