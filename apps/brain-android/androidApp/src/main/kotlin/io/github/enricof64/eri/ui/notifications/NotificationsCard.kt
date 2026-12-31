// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.notifications

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.provider.Settings
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.NotificationsOff
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.R
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.profile.assistantSentenceName
import io.github.enricof64.eri.push.Notifier
import io.github.enricof64.eri.push.PushManager
import io.github.enricof64.eri.shared.profile.ProfilesState
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

private tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}

private fun Context.hasNotificationPermission() = Notifier.hasPermission(this)

/** ntfy da F-Droid se c'è un market, altrimenti la pagina web di F-Droid. */
private fun Context.openNtfyInstall() {
    val tries = listOf(
        Intent(Intent.ACTION_VIEW, "market://details?id=${PushManager.NTFY_PACKAGE}".toUri()),
        Intent(Intent.ACTION_VIEW, "https://f-droid.org/packages/${PushManager.NTFY_PACKAGE}/".toUri()),
    )
    for (i in tries) {
        try { startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); return } catch (_: Exception) {}
    }
}

private fun Context.openAppNotificationSettings() {
    try {
        startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
            .putExtra(Settings.EXTRA_APP_PACKAGE, packageName).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    } catch (_: Exception) {}
}

/**
 * Riquadro «Notifiche» nel foglio dei profili: permesso, distributore
 * UnifiedPush (ntfy), stato per profilo e notifica di prova.
 */
@Composable
fun NotificationsCard(profiles: ProfilesState) {
    val ctx = LocalContext.current
    val res = LocalResources.current
    val scope = rememberCoroutineScope()
    val st by PushManager.state.collectAsStateWithLifecycle()
    var permission by remember { mutableStateOf(ctx.hasNotificationPermission()) }
    var rationale by remember { mutableStateOf(false) }
    val assistant = remember { runCatching { ctx.container.profiles.assistantSentenceName() }.getOrDefault("ERI") }
    var busy by remember { mutableStateOf(false) }
    var testResult by remember { mutableStateOf<String?>(null) }
    var testing by remember { mutableStateOf(false) }

    LaunchedEffect(profiles.profiles.map { it.id }) { PushManager.refresh(ctx) }

    fun enable() {
        val act = ctx.findActivity() ?: return
        busy = true
        PushManager.enable(act) { ok ->
            busy = false
            if (!ok) Toast.makeText(ctx, res.getString(R.string.notif_set_toast_no_distributor), Toast.LENGTH_LONG).show()
        }
    }

    val askPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        permission = granted
        if (granted) enable()
        else Toast.makeText(ctx, res.getString(R.string.notif_set_toast_no_permission), Toast.LENGTH_LONG).show()
    }

    val active = st.enabled && st.distributor != null && permission
    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = Modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    when { active -> Icons.Rounded.NotificationsActive; st.enabled -> Icons.Rounded.Notifications; else -> Icons.Rounded.NotificationsOff },
                    null, tint = if (active) BrainTheme.colors.aqua else BrainTheme.colors.amber, modifier = Modifier.size(28.dp),
                )
                Spacer(Modifier.width(Space.lg))
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.notif_set_title), style = MaterialTheme.typography.titleSmall)
                    Text(
                        when {
                            !st.distributorInstalled -> stringResource(R.string.notif_set_need_distributor)
                            !permission && st.enabled -> stringResource(R.string.notif_set_android_blocks)
                            !st.enabled -> stringResource(R.string.notif_set_off, assistant)
                            st.distributor == null -> stringResource(R.string.notif_set_waiting)
                            else -> stringResource(R.string.notif_set_active_via, if (st.distributor == PushManager.NTFY_PACKAGE) "ntfy" else st.distributor.orEmpty())
                        },
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            if (st.enabled) {
                profiles.profiles.forEach { p ->
                    val ps = st.profiles[p.id]
                    Text(
                        "• ${p.name}: " + when {
                            ps?.error != null -> ps.error
                            ps?.registered == true -> stringResource(R.string.notif_set_registered)
                            else -> stringResource(R.string.notif_set_registering)
                        },
                        style = MaterialTheme.typography.bodySmall,
                        color = if (ps?.error != null) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(top = Space.xs),
                    )
                }
            }
            if (permission) ChannelsList()
            Spacer(Modifier.size(Space.md))
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalAlignment = Alignment.CenterVertically) {
                when {
                    !st.distributorInstalled -> {
                        OutlinedButton(onClick = { ctx.openNtfyInstall() }) { Text(stringResource(R.string.notif_set_install)) }
                        TextButton(onClick = { PushManager.refresh(ctx) }) { Text(stringResource(R.string.notif_set_recheck)) }
                    }
                    !permission -> OutlinedButton(onClick = { rationale = true }, enabled = !busy) { Text(stringResource(R.string.notif_set_enable)) }
                    !st.enabled || st.distributor == null -> OutlinedButton(onClick = { enable() }, enabled = !busy) { Text(stringResource(R.string.notif_set_enable)) }
                    else -> {
                        OutlinedButton(onClick = {
                            testing = true
                            scope.launch {
                                val text = PushManager.sendTest(ctx)
                                testResult = text
                                testing = false
                                Toast.makeText(ctx, text, Toast.LENGTH_LONG).show()
                            }
                        }, enabled = !testing) { Text(stringResource(R.string.notif_set_send_test)) }
                        TextButton(onClick = { ctx.openAppNotificationSettings() }) { Text(stringResource(R.string.notif_set_channels)) }
                        TextButton(onClick = { scope.launch { PushManager.disable(ctx) } }) { Text(stringResource(R.string.notif_set_disable)) }
                    }
                }
            }
            testResult?.let {
                Text(
                    it, style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(top = Space.xs),
                )
            }
        }
    }

    if (rationale) {
        AlertDialog(
            onDismissRequest = { rationale = false },
            title = { Text(stringResource(R.string.notif_set_allow_title)) },
            text = {
                Text(stringResource(R.string.notif_set_allow_body, assistant))
            },
            confirmButton = {
                TextButton(onClick = {
                    rationale = false
                    if (ctx.hasNotificationPermission()) { permission = true; enable() }
                    else askPermission.launch(Manifest.permission.POST_NOTIFICATIONS)  // qui SDK ≥ 33: sotto il permesso è implicito
                }) { Text(stringResource(R.string.notif_set_continue)) }
            },
            dismissButton = { TextButton(onClick = { rationale = false }) { Text(stringResource(R.string.notif_set_not_now)) } },
        )
    }
}

private fun importanceLabel(ctx: Context, importance: Int, exists: Boolean): String = when {
    !exists -> ctx.getString(R.string.channel_importance_missing)
    importance >= android.app.NotificationManager.IMPORTANCE_HIGH -> ctx.getString(R.string.channel_importance_high)
    importance == android.app.NotificationManager.IMPORTANCE_DEFAULT -> ctx.getString(R.string.channel_importance_default)
    importance == android.app.NotificationManager.IMPORTANCE_NONE -> ctx.getString(R.string.channel_importance_none)
    else -> ctx.getString(R.string.channel_importance_low)
}

/**
 * Each notification channel with its CURRENT importance as Android reports it.
 * Channels the app wants as popups (approvals, alerts, ERI answers) that are
 * quieter than that get a button to their system page: Android never lets an
 * app raise a channel itself, only the user can.
 */
@Composable
private fun ChannelsList() {
    val ctx = LocalContext.current
    val localRes = LocalResources.current
    var refresh by remember { mutableStateOf(0) }
    LifecycleResumeEffect(Unit) { refresh++; onPauseOrDispose { } }
    val states = remember(refresh) { Notifier.channelStates(ctx) }
    val appEnabled = remember(refresh) { androidx.core.app.NotificationManagerCompat.from(ctx).areNotificationsEnabled() }
    Column(Modifier.padding(top = Space.md)) {
        Text(stringResource(Res.string.channels_title), style = MaterialTheme.typography.labelLarge)
        if (!appEnabled) {
            Text(stringResource(Res.string.channels_app_off), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.error)
            TextButton(onClick = { ctx.openAppNotificationSettings() }) { Text(stringResource(Res.string.channels_open_app)) }
        }
        states.forEach { cs ->
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.weight(1f)) {
                    Text(cs.channel.label, style = MaterialTheme.typography.bodyMedium)
                    Text(
                        importanceLabel(ctx, cs.importance, cs.exists) +
                            if (cs.tooQuiet) " · " + localRes.getString(R.string.channel_should_popup) else "",
                        style = MaterialTheme.typography.bodySmall,
                        color = if (cs.tooQuiet) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                if (cs.tooQuiet) {
                    TextButton(onClick = {
                        try { ctx.startActivity(Notifier.channelSettingsIntent(ctx, cs.channel.id)) }
                        catch (_: Exception) { ctx.openAppNotificationSettings() }
                    }) { Text(stringResource(Res.string.channel_fix)) }
                }
            }
        }
    }
}
