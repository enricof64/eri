// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.ui

import android.Manifest
import android.os.Build
import android.text.format.DateUtils
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Alarm
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import io.github.enricof64.eri.tasks.screens.TaskSettingsContent
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.ui.Modifier
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.TasksContainer
import io.github.enricof64.eri.tasks.push.TasksPushManager
import io.github.enricof64.eri.tasks.reminders.ReminderScheduler
import io.github.enricof64.eri.tasks.sync.SyncCoordinator
import io.github.enricof64.eri.tasks.sync.SyncStatus
import io.github.enricof64.eri.ui.account.AccountSection
import io.github.enricof64.eri.ui.account.AccountViewModel
import io.github.enricof64.eri.ui.components.SectionCard
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space

/** Settings on Android: the shared [TaskSettingsContent] with the phone's pieces (permissions, notifications, account) in its slots. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(
    app: TasksContainer,
    profile: Profile,
    vm: TasksViewModel,
    account: AccountViewModel,
    sync: SyncCoordinator,
    status: SyncStatus,
    online: Boolean,
    onBack: () -> Unit,
) {
    val ctx = LocalContext.current
    val ui by vm.ui.collectAsStateWithLifecycle()
    val push by TasksPushManager.state.collectAsStateWithLifecycle()
    val notif = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
    TaskSettingsContent(
        profileKey = profile.id, api = { app.api() }, refresh = { sync.refresh() }, syncNow = { sync.syncNow(force = true) }, status = status, online = online,
        lists = ui.lists, hidden = ui.hidden, me = ui.me, pushEnabled = push.enabled,
        onSetHidden = vm::setHidden, onBack = onBack,
        relativeAgo = { last -> DateUtils.getRelativeTimeSpanString(last, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS).toString() },
        themePicker = { io.github.enricof64.eri.ui.components.BrainThemePicker() },
        notifications = { NotificationsSection() },
        // SPEC brain-assist §188.1: the person's notification channels, the same as on the web
        notifyChannels = { io.github.enricof64.eri.ui.prefs.NotifyPrefsCard(app.profiles, app.http) },
        reminders = {
            SectionCard(title = stringResource(R.string.reminders_settings), icon = Icons.Rounded.Alarm, accent = BrainColors.Amber) {
                Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(stringResource(R.string.notifications_on), Modifier.weight(1f))
                        val on = ReminderScheduler.notificationsAllowed(ctx)
                        if (on) Text("✓") else TextButton(onClick = {
                            if (Build.VERSION.SDK_INT >= 33) notif.launch(Manifest.permission.POST_NOTIFICATIONS)
                        }) { Text(stringResource(R.string.allow)) }
                    }
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(stringResource(R.string.exact_on), Modifier.weight(1f))
                        if (ReminderScheduler.canExact(ctx)) Text("✓")
                        else TextButton(onClick = { ctx.startActivity(ReminderScheduler.exactSettingsIntent(ctx)) }) { Text(stringResource(R.string.allow)) }
                    }
                }
            }
        },
        account = { AccountSection(account, online, lastSyncAt = status.lastSyncAt) },
    )
}
