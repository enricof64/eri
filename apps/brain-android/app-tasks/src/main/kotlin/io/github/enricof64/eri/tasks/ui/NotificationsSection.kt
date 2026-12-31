// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.ui

import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.tasks.screens.accent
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
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.push.TasksNotifier
import io.github.enricof64.eri.tasks.push.TasksPushChannel
import io.github.enricof64.eri.tasks.push.TasksPushManager
import io.github.enricof64.eri.ui.components.SectionCard
import io.github.enricof64.eri.ui.theme.Space

/**
 * «Notifiche»: ERI Task's own push (SPEC §36.9) for the shared lists. Off →
 * the server keeps sending them to Second Brain. Turning it on asks for the
 * notification permission (Android 13+), picks the UnifiedPush distributor
 * and registers every profile with its own token (only this person's devices).
 */
@Composable
fun NotificationsSection() {
    val context = LocalContext.current
    val st by TasksPushManager.state.collectAsStateWithLifecycle()
    var denied by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { TasksPushManager.refresh(context.applicationContext) }
    val enable = {
        (context as? Activity)?.let { a -> TasksPushManager.enable(a) { } }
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
                    if (!on) TasksPushManager.disable(context.applicationContext)
                    else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !TasksNotifier.hasPermission(context))
                        askPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
                    else enable()
                })
            }
            val status = when {
                denied -> stringResource(R.string.notif_settings_denied)
                st.enabled && !st.distributorInstalled -> stringResource(R.string.notif_settings_no_distributor)
                st.enabled && st.error != null -> stringResource(R.string.notif_settings_error, st.error ?: "")
                st.enabled && !TasksNotifier.canNotify(context) -> stringResource(R.string.notif_settings_denied)
                st.enabled && st.registered -> stringResource(R.string.notif_settings_ok)
                st.enabled -> stringResource(R.string.notif_settings_pending)
                else -> null
            }
            status?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            if (st.enabled) {
                listOf(
                    TasksPushChannel.SHARED to R.string.notif_settings_channel_shared,
                    TasksPushChannel.REMINDERS to R.string.notif_settings_channel_reminders,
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
