// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import android.Manifest
import io.github.enricof64.eri.ui.theme.BrainTheme
import android.app.Activity
import android.content.Intent
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.push.ChatNotifier
import io.github.enricof64.eri.chat.push.ChatPushChannel
import io.github.enricof64.eri.chat.push.ChatPushManager
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * «Notifiche» in ERI Chat's account page: an explicit toggle for this app's
 * own push (chat answers, ERI Code, approvals asked from a chat). Without it
 * those notifications keep arriving in Second Brain (server fallback).
 */
@Composable
fun NotificationsSection(modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val st by ChatPushManager.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { ChatPushManager.refresh(context.applicationContext) }
    val enable = {
        (context as? Activity)?.let { a -> ChatPushManager.enable(a) { } }
        Unit
    }
    val askPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) enable()
    }
    Surface(shape = MaterialTheme.shapes.large, color = BrainTheme.colors.s2, modifier = modifier.fillMaxWidth()) {
        Column(Modifier.padding(Space.md)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(Res.string.notif_settings_title), style = MaterialTheme.typography.titleSmall)
                    Text(stringResource(Res.string.notif_settings_body), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
                }
                Switch(checked = st.enabled, onCheckedChange = { on ->
                    if (!on) ChatPushManager.disable(context.applicationContext)
                    else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !ChatNotifier.hasPermission(context))
                        askPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
                    else enable()
                })
            }
            val status = when {
                st.enabled && !st.distributorInstalled -> stringResource(Res.string.notif_settings_no_distributor)
                st.enabled && st.error != null -> stringResource(Res.string.notif_settings_error, st.error ?: "")
                st.enabled && st.registered -> stringResource(Res.string.notif_settings_ok)
                st.enabled -> stringResource(Res.string.notif_settings_pending)
                else -> null
            }
            status?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2, modifier = Modifier.padding(top = Space.xs)) }
            if (st.enabled) {
                listOf(
                    ChatPushChannel.ANSWERS to Res.string.notif_settings_channel_answers,
                    ChatPushChannel.APPROVALS to Res.string.notif_settings_channel_approvals,
                    ChatPushChannel.OTHER to Res.string.notif_settings_channel_other,
                ).forEach { (ch, label) ->
                    TextButton(onClick = {
                        context.startActivity(Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS)
                            .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)
                            .putExtra(Settings.EXTRA_CHANNEL_ID, ch.id))
                    }) { Text(stringResource(label)) }
                }
                Text(stringResource(Res.string.notif_settings_quiet), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            }
            if (st.enabled) TextButton(onClick = {
                context.startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                    .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName))
            }) { Text(stringResource(Res.string.notif_settings_system)) }
        }
    }
}
