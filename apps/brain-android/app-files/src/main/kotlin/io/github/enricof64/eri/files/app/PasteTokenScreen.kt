// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import io.github.enricof64.eri.ui.components.BrainTopBar
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.Space
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.AddressProblem
import io.github.enricof64.eri.files.ConnectionResult
import io.github.enricof64.eri.files.FilesTokenSignIn
import io.github.enricof64.eri.files.R
import kotlinx.coroutines.launch

/**
 * "Paste an ERI Files token": for a self-hosted install, a service account, or when there is no ERI profile. The token (`erif_...`) is the Files
 * server's own credential. It is saved only after the server at the address has answered it with its list of spaces.
 */
@Composable
internal fun PasteTokenScreen(app: FilesContainer, back: () -> Unit) {
    val signIn = remember { FilesTokenSignIn(app.http) }
    var address by remember { mutableStateOf("") }
    var token by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var result by remember { mutableStateOf<FilesTokenSignIn.Result?>(null) }
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxSize().safeDrawingPadding()) {
    BrainTopBar(stringResource(R.string.paste_title), onBack = back, backLabel = stringResource(R.string.paste_back))
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Space.margin, vertical = Space.md), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(R.string.paste_intro), style = BrainType.body, color = BrainTheme.colors.t2)
        OutlinedTextField(address, { address = it; result = null }, singleLine = true, label = { Text(stringResource(R.string.paste_address)) }, shape = RoundedCornerShape(Radii.field), modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
        OutlinedTextField(token, { token = it; result = null }, singleLine = true, label = { Text(stringResource(R.string.paste_token)) }, visualTransformation = PasswordVisualTransformation(), shape = RoundedCornerShape(Radii.field), modifier = Modifier.fillMaxWidth())
        if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        result?.let { r ->
            val text = when (r) {
                is FilesTokenSignIn.Result.Ok -> null
                is FilesTokenSignIn.Result.BadToken -> stringResource(R.string.paste_bad_token)
                is FilesTokenSignIn.Result.BadAddress -> stringResource(if (r.problem == AddressProblem.PLAIN_HTTP_OUTSIDE_LAN) R.string.paste_http_lan else R.string.paste_bad_address)
                is FilesTokenSignIn.Result.Refused -> stringResource(
                    when (r.why) {
                        ConnectionResult.TokenRejected -> R.string.paste_rejected
                        ConnectionResult.Unreachable -> R.string.paste_unreachable
                        ConnectionResult.PlainHttpBlocked -> R.string.paste_http_blocked
                        ConnectionResult.WrongHost -> R.string.paste_wrong_host
                        else -> R.string.paste_error
                    },
                )
            }
            text?.let { Text(it, style = BrainType.bodySmall, color = MaterialTheme.colorScheme.error) }
        }
        Button(onClick = {
            scope.launch {
                busy = true
                val r = signIn.check(address, token)
                result = r
                busy = false
                if (r is FilesTokenSignIn.Result.Ok) app.addFilesTokenProfile(r.url, token.trim())
            }
        }, enabled = !busy && address.isNotBlank() && token.isNotBlank()) { Text(stringResource(R.string.paste_save)) }
        OutlinedButton(back) { Text(stringResource(R.string.paste_back)) }
    }
    }
}
