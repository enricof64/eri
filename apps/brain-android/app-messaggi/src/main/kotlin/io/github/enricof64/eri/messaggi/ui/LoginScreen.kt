// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.ui.theme.BrainTheme
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/**
 * Login to the homeserver with the owner's own Matrix account. No invite/QR flow
 * here (unlike the Second Brain apps): this is a direct `m.login.password`
 * against the homeserver, so the only inputs are the three the Matrix
 * Client-Server API asks for.
 */
@Composable
fun LoginScreen(
    defaultHomeserverUrl: String,
    loading: Boolean,
    error: String?,
    timedOut: Boolean = false,
    onSignIn: (homeserverUrl: String, username: String, password: String) -> Unit,
) {
    val c = BrainTheme.colors
    var homeserver by remember { mutableStateOf(defaultHomeserverUrl) }
    var username by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    // a press with a field empty used to do nothing (the button was disabled): now it says what is missing
    var missing by remember { mutableStateOf(false) }

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.Center) {
        Text(stringResource(R.string.app_name), style = MaterialTheme.typography.headlineSmall, color = c.t1)
        Text(
            stringResource(Res.string.login_subtitle), style = MaterialTheme.typography.bodyMedium, color = c.t3,
            modifier = Modifier.padding(top = 4.dp, bottom = 24.dp),
        )

        OutlinedTextField(
            value = homeserver, onValueChange = { homeserver = it },
            label = { Text(stringResource(Res.string.login_homeserver)) },
            singleLine = true,
            modifier = Modifier.fillMaxWidth().padding(bottom = 12.dp),
        )
        OutlinedTextField(
            value = username, onValueChange = { username = it },
            label = { Text(stringResource(Res.string.login_username)) },
            singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Text),
            modifier = Modifier.fillMaxWidth().padding(bottom = 12.dp),
        )
        OutlinedTextField(
            value = password, onValueChange = { password = it },
            label = { Text(stringResource(Res.string.login_password)) },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
            modifier = Modifier.fillMaxWidth().padding(bottom = 20.dp),
        )

        val shown = when {
            missing && (homeserver.isBlank() || username.isBlank() || password.isBlank()) -> stringResource(Res.string.login_fill_all)
            timedOut -> stringResource(Res.string.login_timeout)
            else -> error
        }
        if (shown != null) {
            Text(shown, color = c.rose, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(bottom = 12.dp))
        }

        Button(
            onClick = {
                if (homeserver.isBlank() || username.isBlank() || password.isBlank()) missing = true
                else { missing = false; onSignIn(homeserver, username.trim(), password) }
            },
            enabled = !loading,
            modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp),
        ) {
            if (loading) {
                CircularProgressIndicator(modifier = Modifier.size(20.dp), strokeWidth = 2.dp)
            } else {
                Text(stringResource(Res.string.login_sign_in))
            }
        }
    }
}
