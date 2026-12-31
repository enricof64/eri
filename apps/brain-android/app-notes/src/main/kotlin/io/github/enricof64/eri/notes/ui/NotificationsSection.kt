// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.ui

import io.github.enricof64.eri.ui.theme.BrainTheme
import android.Manifest
import android.app.Activity
import android.content.Intent
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.notes.push.NotesNotifier
import io.github.enricof64.eri.notes.push.NotesPushChannel
import io.github.enricof64.eri.notes.push.NotesPushManager
import io.github.enricof64.eri.ui.components.SectionCard
import io.github.enricof64.eri.ui.theme.Space

/**
 * «Notifiche»: ERI Note's own push (SPEC §185), the same section as ERI Task's.
 * Off → nothing about notes is sent to this phone (no ERI Brain fallback). Turning it on asks for
 * the notification permission (Android 13+), picks the UnifiedPush distributor and
 * registers every profile with its own token (only this person's devices).
 */
@Composable
fun NotificationsSection() {
    val context = LocalContext.current
    val st by NotesPushManager.state.collectAsStateWithLifecycle()
    var denied by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { NotesPushManager.refresh(context.applicationContext) }
    val enable = {
        (context as? Activity)?.let { a -> NotesPushManager.enable(a) { } }
        Unit
    }
    val askPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        denied = !granted
        if (granted) enable()
    }
    SectionCard(title = stringResource(R.string.notif_settings_title), icon = Icons.Rounded.Notifications, accent = BrainTheme.colors.aqua) {
        Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.notif_settings_toggle), style = MaterialTheme.typography.bodyLarge)
                    Text(stringResource(R.string.notif_settings_body), style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                Switch(checked = st.enabled, onCheckedChange = { on ->
                    if (!on) NotesPushManager.disable(context.applicationContext)
                    else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !NotesNotifier.hasPermission(context))
                        askPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
                    else enable()
                })
            }
            val status = when {
                denied -> stringResource(R.string.notif_settings_denied)
                st.enabled && !st.distributorInstalled -> stringResource(R.string.notif_settings_no_distributor)
                st.enabled && st.error != null -> stringResource(R.string.notif_settings_error, st.error ?: "")
                st.enabled && !NotesNotifier.canNotify(context) -> stringResource(R.string.notif_settings_denied)
                st.enabled && st.registered -> stringResource(R.string.notif_settings_ok)
                st.enabled -> stringResource(R.string.notif_settings_pending)
                else -> null
            }
            status?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            if (st.enabled) {
                listOf(
                    NotesPushChannel.NOTES to R.string.notif_settings_channel_notes,
                    NotesPushChannel.REMINDERS to R.string.notif_settings_channel_reminders,
                ).forEach { (ch, label) ->
                    TextButton(onClick = {
                        context.startActivity(Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS)
                            .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)
                            .putExtra(Settings.EXTRA_CHANNEL_ID, ch.id))
                    }) { Text(stringResource(label)) }
                }
                Text(stringResource(R.string.notif_settings_quiet), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (st.enabled || denied) TextButton(onClick = {
                context.startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                    .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName))
            }) { Text(stringResource(R.string.notif_settings_system)) }
        }
    }
}
