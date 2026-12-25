// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.assistantLabel
import android.Manifest
import io.github.enricof64.eri.ui.theme.BrainTheme
import android.content.Context
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.LifecycleStartEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.assist.location.AndroidLocationSource
import io.github.enricof64.eri.assist.location.LocationSharePrefs
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.shared.device.CurrentLocationTool
import io.github.enricof64.eri.shared.device.PhoneLocationReader
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withTimeoutOrNull
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * SPEC §40 in ERI Chat: the phone's position when the server asks for it
 * (`current_location`), the permission asked on first use with a rationale,
 * and «Condividi la posizione con ERI quando serve» per profile.
 *
 * [ChatLocationGate] connects the view model (which answers the server) to
 * the screen (which can show a dialog): a read is refused unless the chat is
 * on screen ([ChatLocationGate.visible]), so nothing runs in the background.
 */
object ChatLocationGate {
    private val _pending = MutableStateFlow<CompletableDeferred<Boolean>?>(null)
    val pending: StateFlow<CompletableDeferred<Boolean>?> = _pending.asStateFlow()

    /** The chat is on screen (STARTED), so a dialog can be shown and a read is «in use». */
    @Volatile var visible: Boolean = false

    /** Shows the rationale + the system dialog; true when a location permission was granted. */
    suspend fun ask(): Boolean {
        if (!visible) return false
        val d = CompletableDeferred<Boolean>()
        _pending.value?.complete(false)
        _pending.value = d
        return try {
            withTimeoutOrNull(ASK_TIMEOUT_MS) { d.await() } ?: false
        } finally {
            if (_pending.value === d) _pending.value = null
        }
    }

    fun answer(granted: Boolean) {
        _pending.value?.complete(granted)
        _pending.value = null
    }

    /** The server waits for the answer: a forgotten dialog must not hold the turn forever. */
    private const val ASK_TIMEOUT_MS = 60_000L
}

/** The `current_location` tool of ERI Chat for [profileId]. */
fun chatLocationTool(context: Context, profileId: String): CurrentLocationTool {
    val app = context.applicationContext
    return CurrentLocationTool(
        reader = PhoneLocationReader(AndroidLocationSource(app), nowMs = { System.currentTimeMillis() }),
        enabled = { LocationSharePrefs(app).enabled(profileId) },
        foreground = { ChatLocationGate.visible },
        ensurePermission = { ChatLocationGate.ask() },
    )
}

private val LOCATION_PERMISSIONS = arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)

/** On screen while the chat is: marks it visible and shows the permission rationale when asked. */
@Composable
fun LocationPermissionHost() {
    LifecycleStartEffect(Unit) {
        ChatLocationGate.visible = true
        onStopOrDispose {
            ChatLocationGate.visible = false
            ChatLocationGate.answer(false)
        }
    }
    val pending by ChatLocationGate.pending.collectAsStateWithLifecycle()
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { res ->
        // «approssimativa» (coarse only) is a valid answer
        ChatLocationGate.answer(res.values.any { it })
    }
    if (pending != null) {
        AlertDialog(
            onDismissRequest = { ChatLocationGate.answer(false) },
            title = { Text(stringResource(Res.string.location_permission_title, assistantLabel())) },
            text = { Text(stringResource(Res.string.location_permission_body)) },
            confirmButton = { TextButton(onClick = { launcher.launch(LOCATION_PERMISSIONS) }) { Text(stringResource(Res.string.location_permission_allow)) } },
            dismissButton = { TextButton(onClick = { ChatLocationGate.answer(false) }) { Text(stringResource(Res.string.location_permission_not_now)) } },
        )
    }
}

/** «Condividi la posizione con ERI quando serve» in the account page, for the active profile. */
@Composable
fun LocationSection(profileId: String, modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val prefs = remember { LocationSharePrefs(context) }
    var on by remember(profileId) { mutableStateOf(prefs.enabled(profileId)) }
    var refresh by remember { mutableIntStateOf(0) }
    LifecycleResumeEffect(Unit) { refresh++; onPauseOrDispose { } }
    val granted = remember(refresh) { AndroidLocationSource(context).hasAny() }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { refresh++ }
    Surface(shape = MaterialTheme.shapes.large, color = BrainTheme.colors.s2, modifier = modifier.fillMaxWidth()) {
        Column(Modifier.padding(Space.md)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(Res.string.location_share_title, assistantLabel()), style = MaterialTheme.typography.titleSmall)
                    Text(stringResource(Res.string.location_share_body), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
                }
                Switch(checked = on, onCheckedChange = { v -> on = v; prefs.setEnabled(profileId, v) })
            }
            if (on && !granted) {
                TextButton(onClick = { ask.launch(LOCATION_PERMISSIONS) }) { Text(stringResource(Res.string.location_permission_allow)) }
            }
        }
    }
}
