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
import androidx.compose.foundation.text.KeyboardOptions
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
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.AddressProblem
import io.github.enricof64.eri.files.ConnectionResult
import io.github.enricof64.eri.files.FilesAction
import io.github.enricof64.eri.files.FilesAddress
import io.github.enricof64.eri.files.FilesAddressStore
import io.github.enricof64.eri.files.FilesTokenSignIn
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
    var reload by remember { mutableStateOf(0) }
    val load by produceState<FilesLoad<List<SharedFolder>>?>(null, env, reload) { value = null; value = env.repo.shared() }
    Column(Modifier.fillMaxWidth()) {
        Text(stringResource(Res.string.shared_folders_title), Modifier.padding(start = 16.dp, top = 16.dp, end = 16.dp), style = MaterialTheme.typography.titleSmall)
        when (val l = load) {
            null -> LinearProgressIndicator(Modifier.fillMaxWidth().padding(16.dp))
            is FilesLoad.Failed -> ErrorBox(l.error) { reload++ }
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
    ConnectionResult.PlainHttpBlocked -> stringResource(Res.string.server_http_blocked)
    is ConnectionResult.ServerError -> stringResource(Res.string.server_error, r.status)
    ConnectionResult.NoAddress -> stringResource(Res.string.server_no_address)
}

/** What the "Files server" screen runs on when there is no profile to ask (the demo, an unresolvable profile): an empty address and nothing to test. */
private object NoProfileStore : FilesAddressStore {
    override val serverUrl: String = ""
    override val filesUrl: String? = null
    override suspend fun test(filesUrl: String?): ConnectionResult = ConnectionResult.NoAddress
    override suspend fun save(filesUrl: String?) = Unit
}

/**
 * The "Files server" screen: set, test and clear the profile's own files address, and connect with a device token. The address field
 * and the token field are ALWAYS there (also in the demo and with no address): without a profile the token is what makes one.
 * Save is possible only after a files server accepted the token.
 */
@Composable
internal fun FilesServerScreen(env: FilesEnv, close: () -> Unit) {
    FileBrowserBackHandler(true, close)
    val store = env.address ?: NoProfileStore
    val connect = env.connect
    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(Modifier.fillMaxSize().screenInsets()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(close) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(Res.string.close)) }
                Text(stringResource(Res.string.server_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
            }
            val ctl = remember(store) { FilesAddressController(store) }
            val ui by ctl.state.collectAsState()
            val scope = rememberCoroutineScope()
            var token by remember { mutableStateOf("") }
            var tokenResult by remember { mutableStateOf<FilesTokenSignIn.Result?>(null) }
            var testingToken by remember { mutableStateOf(false) }
            var connected by remember { mutableStateOf(false) }
            val hasToken = connect != null && token.isNotBlank()
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                if (env.demo) Text(stringResource(Res.string.demo_exit_hint), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Text(stringResource(Res.string.server_intro), style = MaterialTheme.typography.bodyMedium)
                val bad = (ui.address as? FilesAddress.Invalid)?.problem
                OutlinedTextField(
                    ui.input, { tokenResult = null; ctl.edit(it) }, singleLine = true, isError = bad != null,
                    label = { Text(stringResource(Res.string.server_address)) },
                    supportingText = bad?.let { { Text(stringResource(if (it == AddressProblem.PLAIN_HTTP_OUTSIDE_LAN) Res.string.server_http_lan else Res.string.server_bad_address)) } },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                    modifier = Modifier.fillMaxWidth(),
                )
                Text(
                    ui.resolved?.let { stringResource(Res.string.server_used, it) } ?: stringResource(Res.string.server_none),
                    style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                if (connect != null) {
                    OutlinedTextField(
                        token, { token = it; tokenResult = null; connected = false }, singleLine = true,
                        label = { Text(stringResource(Res.string.server_token)) },
                        supportingText = { Text(stringResource(Res.string.server_token_hint)) },
                        visualTransformation = PasswordVisualTransformation(),
                        isError = tokenResult is FilesTokenSignIn.Result.BadToken,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                val busy = ui.testing || testingToken
                OutlinedButton({
                    if (hasToken) scope.launch { testingToken = true; tokenResult = connect!!.check(ui.input, token); testingToken = false }
                    else scope.launch { ctl.test() }
                }, enabled = !busy && bad == null) { Text(stringResource(Res.string.server_test)) }
                if (busy) { LinearProgressIndicator(Modifier.fillMaxWidth()); Text(stringResource(Res.string.server_testing)) }
                if (hasToken) {
                    tokenResult?.let { r ->
                        when (r) {
                            is FilesTokenSignIn.Result.Ok -> Text(stringResource(Res.string.server_ok, r.spaces), color = MaterialTheme.colorScheme.primary)
                            FilesTokenSignIn.Result.BadToken -> Text(stringResource(Res.string.server_token_bad), color = MaterialTheme.colorScheme.error)
                            is FilesTokenSignIn.Result.BadAddress -> Text(stringResource(if (r.problem == AddressProblem.PLAIN_HTTP_OUTSIDE_LAN) Res.string.server_http_lan else Res.string.server_bad_address), color = MaterialTheme.colorScheme.error)
                            is FilesTokenSignIn.Result.Refused -> Text(connectionText(r.why), color = MaterialTheme.colorScheme.error)
                        }
                    }
                    val ok = tokenResult as? FilesTokenSignIn.Result.Ok
                    Button({ scope.launch { connect!!.connect(ok!!.url, token.trim()); connected = true } }, enabled = ok != null && !connected) { Text(stringResource(Res.string.server_connect)) }
                    if (connected) Text(stringResource(Res.string.server_connected), color = MaterialTheme.colorScheme.primary)
                } else {
                    if (env.address == null && connect != null && ui.input.isBlank() && token.isBlank()) Text(stringResource(Res.string.server_need_token), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    ui.result?.let { r ->
                        Text(connectionText(r), color = if (r is ConnectionResult.Ok) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error)
                    }
                    if (env.address != null && ui.address is FilesAddress.Valid) {
                        Button({ scope.launch { ctl.save() } }, enabled = ui.canSave) { Text(stringResource(Res.string.server_save)) }
                        // only for "could not be asked now": a wrong host or a refused token is never saved
                        if (ui.canSaveUntested) TextButton({ scope.launch { ctl.save(untested = true) } }) { Text(stringResource(Res.string.server_save_untested)) }
                    }
                    if (env.address != null && ctl.hasOwn) {
                        TextButton({ scope.launch { ctl.clear() } }) { Text(stringResource(Res.string.server_clear)) }
                    }
                    if (ui.saved) Text(stringResource(Res.string.server_saved), color = MaterialTheme.colorScheme.primary)
                }
            }
        }
    }
}
