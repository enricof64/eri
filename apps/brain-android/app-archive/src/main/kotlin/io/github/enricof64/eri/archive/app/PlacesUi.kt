// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.archive.R
import io.github.enricof64.eri.archive.remote.DavClient
import io.github.enricof64.eri.archive.remote.PlaceForm
import io.github.enricof64.eri.archive.remote.PlaceProblem
import io.github.enricof64.eri.archive.remote.PlaceRecord
import io.github.enricof64.eri.archive.remote.RemoteFailure
import io.github.enricof64.eri.archive.smb.SmbFeature
import io.github.enricof64.eri.archive.smb.SmbRemote
import kotlinx.coroutines.launch

private enum class AddStep { CHOOSE, DAV, SMB }

/**
 * «Add a place» (spec 1000.2, screen 8): big choices, then a short form. A file server is tried (a real answer to these credentials)
 * before it is saved, and the password goes to the Keystore, never to the list of places.
 */
@Composable
internal fun AddPlaceScreen(app: ArchiveContainer, back: () -> Unit, eriFiles: () -> Unit, added: (String) -> Unit) {
    var step by rememberSaveable { mutableStateOf(AddStep.CHOOSE) }
    BackHandler { if (step == AddStep.CHOOSE) back() else step = AddStep.CHOOSE }
    when (step) {
        AddStep.CHOOSE -> Column(Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(stringResource(R.string.add_title), style = MaterialTheme.typography.headlineSmall, modifier = Modifier.semantics { heading() })
            Text(stringResource(R.string.add_intro), style = MaterialTheme.typography.bodyLarge)
            Button(eriFiles, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.add_eri_files)) }
            Button({ step = AddStep.DAV }, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.add_file_server)) }
            if (SmbFeature.available) Button({ step = AddStep.SMB }, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.add_smb)) }
            Text(stringResource(R.string.add_auto), style = MaterialTheme.typography.bodyMedium)
            OutlinedButton(back, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_back)) }
        }
        AddStep.DAV -> DavForm(app, back = { step = AddStep.CHOOSE }, added = added)
        AddStep.SMB -> SmbForm(app, back = { step = AddStep.CHOOSE }, added = added)
    }
}

@Composable
private fun DavForm(app: ArchiveContainer, back: () -> Unit, added: (String) -> Unit) {
    var name by rememberSaveable { mutableStateOf("") }
    var address by rememberSaveable { mutableStateOf("") }
    var user by rememberSaveable { mutableStateOf("") }
    // the password is never saved with the screen state
    var password by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf<Int?>(null) }
    val scope = rememberCoroutineScope()
    val texts = PlaceProblem.entries.associateWith { stringResource(placeProblemRes(it)) }
    val failTexts = RemoteFailure.Kind.entries.associateWith { stringResource(remoteFailureRes(it)) }
    var message by remember { mutableStateOf<String?>(null) }
    Column(Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(R.string.add_file_server), style = MaterialTheme.typography.headlineSmall, modifier = Modifier.semantics { heading() })
        Text(stringResource(R.string.add_dav_intro), style = MaterialTheme.typography.bodyMedium)
        OutlinedTextField(name, { name = it; message = null }, singleLine = true, label = { Text(stringResource(R.string.add_name)) }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(address, { address = it; message = null }, singleLine = true, label = { Text(stringResource(R.string.add_address)) }, modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
        OutlinedTextField(user, { user = it; message = null }, singleLine = true, label = { Text(stringResource(R.string.add_user)) }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(password, { password = it; message = null }, singleLine = true, label = { Text(stringResource(R.string.add_password)) }, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
        if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        message?.let { Text(it, style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.error) }
        Button(
            onClick = {
                val p = PlaceForm.checkDav(name, address, user)
                val url = PlaceForm.davAddress(address)
                if (p != null || url == null) { message = texts.getValue(p ?: PlaceProblem.ADDRESS); return@Button }
                scope.launch {
                    busy = true
                    val rec = PlaceRecord("", PlaceRecord.Kind.WEBDAV, name.trim(), url, user.trim())
                    val probe = DavClient(app.davHttp, url, rec.user, { password })
                    try {
                        probe.probe()
                        added(app.places.add(rec, password).id)
                    } catch (f: RemoteFailure) {
                        message = failTexts.getValue(f.kind)
                    } finally { busy = false }
                }
            },
            enabled = !busy && name.isNotBlank() && address.isNotBlank() && user.isNotBlank(),
            modifier = Modifier.fillMaxWidth().heightIn(min = BigTarget),
        ) { Text(stringResource(R.string.add_test_save)) }
        OutlinedButton(back, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_back)) }
    }
}

@Composable
private fun SmbForm(app: ArchiveContainer, back: () -> Unit, added: (String) -> Unit) {
    var name by rememberSaveable { mutableStateOf("") }
    var host by rememberSaveable { mutableStateOf("") }
    var share by rememberSaveable { mutableStateOf("") }
    var user by rememberSaveable { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    val texts = PlaceProblem.entries.associateWith { stringResource(placeProblemRes(it)) }
    val failTexts = RemoteFailure.Kind.entries.associateWith { stringResource(remoteFailureRes(it)) }
    Column(Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(R.string.add_smb), style = MaterialTheme.typography.headlineSmall, modifier = Modifier.semantics { heading() })
        Text(stringResource(R.string.add_smb_intro), style = MaterialTheme.typography.bodyMedium)
        OutlinedTextField(name, { name = it; message = null }, singleLine = true, label = { Text(stringResource(R.string.add_name)) }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(host, { host = it; message = null }, singleLine = true, label = { Text(stringResource(R.string.add_smb_host)) }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(share, { share = it; message = null }, singleLine = true, label = { Text(stringResource(R.string.add_smb_share)) }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(user, { user = it; message = null }, singleLine = true, label = { Text(stringResource(R.string.add_user)) }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(password, { password = it; message = null }, singleLine = true, label = { Text(stringResource(R.string.add_password)) }, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
        if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        message?.let { Text(it, style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.error) }
        Button(
            onClick = {
                PlaceForm.checkSmb(name, host, share, user)?.let { message = texts.getValue(it); return@Button }
                val rec = PlaceRecord("", PlaceRecord.Kind.SMB, name.trim(), host.trim(), user.trim(), share.trim())
                scope.launch {
                    busy = true
                    try {
                        val connect = SmbFeature.connector ?: throw RemoteFailure(RemoteFailure.Kind.OTHER)
                        // a real answer to these credentials: list the root once before anything is saved
                        val l = SmbRemote(connect(rec.address, rec.share, rec.user, password)).list("")
                        if (l is Listing.Failed) throw RemoteFailure(SmbRemote.problemOf(l.problem))
                        added(app.places.add(rec, password).id)
                    } catch (f: RemoteFailure) {
                        message = failTexts.getValue(f.kind)
                    } finally { busy = false }
                }
            },
            enabled = !busy && name.isNotBlank() && host.isNotBlank() && share.isNotBlank() && user.isNotBlank(),
            modifier = Modifier.fillMaxWidth().heightIn(min = BigTarget),
        ) { Text(stringResource(R.string.add_test_save)) }
        OutlinedButton(back, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_back)) }
    }
}

internal fun placeProblemRes(p: PlaceProblem): Int = when (p) {
    PlaceProblem.NAME -> R.string.add_p_name
    PlaceProblem.ADDRESS -> R.string.add_p_address
    PlaceProblem.PLAIN_HTTP -> R.string.add_p_plain_http
    PlaceProblem.USER -> R.string.add_p_user
    PlaceProblem.SHARE -> R.string.add_p_share
    PlaceProblem.SMB1 -> R.string.add_p_smb1
    PlaceProblem.ADMIN_SHARE -> R.string.add_p_admin_share
}

internal fun remoteFailureRes(k: RemoteFailure.Kind): Int = when (k) {
    RemoteFailure.Kind.AUTH -> R.string.folder_auth
    RemoteFailure.Kind.DENIED -> R.string.remote_why_denied
    RemoteFailure.Kind.NOT_FOUND -> R.string.remote_why_not_found
    RemoteFailure.Kind.EXISTS -> R.string.remote_why_exists
    RemoteFailure.Kind.NO_SPACE -> R.string.remote_why_no_space
    RemoteFailure.Kind.TOO_LARGE -> R.string.remote_why_too_large
    RemoteFailure.Kind.LOCKED -> R.string.remote_why_locked
    RemoteFailure.Kind.MOVED -> R.string.remote_why_moved
    RemoteFailure.Kind.UNREACHABLE -> R.string.folder_unreachable
    RemoteFailure.Kind.BAD_ANSWER -> R.string.remote_why_bad_answer
    RemoteFailure.Kind.OTHER -> R.string.remote_why_other
}
