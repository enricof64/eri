// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.ui.components.BrainThemeSettingCard
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.heading
import io.github.enricof64.eri.ui.components.BrainTopBar
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import io.github.enricof64.eri.mail.CacheSize
import io.github.enricof64.eri.mail.InboxState
import io.github.enricof64.eri.mail.MailController
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/** Settings: which mailboxes can be organised, how much mail this phone keeps, the app lock, sign-out. Only reachable while unlocked. */
@Composable
internal fun SettingsScreen(env: MailAppEnv, session: MailSession, inbox: InboxState, c: MailController, onBack: () -> Unit, onLeave: () -> Unit) {
    val colors = BrainTheme.colors
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(bottom = Space.xl)) {
        BrainTopBar(stringResource(Res.string.settings_title), onBack = onBack, backLabel = stringResource(Res.string.action_back))
        Column(Modifier.padding(horizontal = Space.margin)) {
            if (inbox.accounts.isNotEmpty()) {
                Section(stringResource(Res.string.settings_accounts))
                inbox.accounts.filter { !it.isAgent }.forEach { a ->
                    Column(Modifier.padding(vertical = Space.xs)) {
                        Text(a.label.ifBlank { a.address }, style = BrainType.body, color = colors.t1)
                        Text(a.address, style = BrainType.meta, color = colors.t3)
                        Text(stringResource(if (a.canWrite) Res.string.settings_writes_on else Res.string.settings_writes_off), style = BrainType.meta, color = if (a.canWrite) colors.aqua else colors.t3)
                    }
                }
            }
            MailClientSettings(inbox, c)
            TemplatesSettings(session, inbox.features.templates)
            Section(stringResource(Res.string.settings_cache))
            val sizes = listOf(CacheSize.RECENT to Res.string.cache_recent, CacheSize.MONTHS_3 to Res.string.cache_3m, CacheSize.MONTHS_12 to Res.string.cache_12m, CacheSize.EVERYTHING to Res.string.cache_all)
            sizes.forEach { (size, label) ->
                Row(Modifier.fillMaxWidth().clickable(role = Role.RadioButton) { c.setCacheSize(size) }, verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(selected = inbox.cacheSize == size, onClick = null, modifier = Modifier.padding(end = Space.sm))
                    Text(stringResource(label), style = BrainType.body, color = colors.t1, modifier = Modifier.padding(vertical = Space.sm))
                }
            }
            Text(stringResource(Res.string.cache_hint), style = BrainType.meta, color = colors.t3)
            Text(stringResource(Res.string.cache_stats, inbox.stats.conversations, inbox.stats.messages), style = BrainType.meta, color = colors.t2, modifier = Modifier.padding(top = Space.xs))
            OutlinedButton(onClick = c::clearCopy, modifier = Modifier.padding(top = Space.sm)) { Text(stringResource(Res.string.cache_clear)) }
            Text(stringResource(Res.string.cache_clear_hint), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(top = Space.xs))
            BrainThemeSettingCard(stringResource(Res.string.theme_title), stringResource(Res.string.theme_blurb), stringArrayResource(Res.array.theme_options), Modifier.padding(top = Space.lg))
            if (!session.demo) env.alerts?.let { NewMailSettings(it) }
            PrivacySettings(env.appLock, env.screenshots)
            TextButton(onClick = onLeave, modifier = Modifier.padding(top = Space.lg)) {
                Text(stringResource(if (session.demo) Res.string.demo_exit else Res.string.sign_out), style = BrainType.label, color = colors.t2)
            }
            if (!session.demo) Text(stringResource(Res.string.sign_out_hint), style = BrainType.meta, color = colors.t3)
        }
    }
}

@Composable
private fun Section(title: String) {
    Text(title, style = BrainType.label, color = BrainTheme.colors.t2, modifier = Modifier.padding(top = Space.lg, bottom = Space.xs).semantics { heading() })
}

/** The lock toggle and the idle time. Only drawn while unlocked (the whole gate is), so a locked app cannot be switched off. */
@Composable
internal fun PrivacySettings(lock: AppLockController, screenshots: io.github.enricof64.eri.ui.privacy.ScreenshotPolicy? = null) {
    val config by lock.config.collectAsState()
    Column(Modifier.fillMaxWidth().padding(top = Space.md)) {
        Section(stringResource(Res.string.privacy_title))
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.privacy_lock_toggle), style = BrainType.body, color = BrainTheme.colors.t1, modifier = Modifier.weight(1f))
            Switch(checked = config.enabled, onCheckedChange = lock::setEnabled)
        }
        Text(stringResource(Res.string.privacy_lock_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
        if (config.enabled) {
            val labels = listOf(stringResource(Res.string.privacy_idle_now), stringResource(Res.string.privacy_idle_1m), stringResource(Res.string.privacy_idle_5m), stringResource(Res.string.privacy_idle_15m))
            val choices = AppLockController.IDLE_CHOICES_MS
            BrainSegmented(labels, choices.indexOf(config.idleTimeoutMs).coerceAtLeast(0), { lock.setIdleTimeoutMs(choices[it]) }, Modifier.fillMaxWidth().padding(top = Space.sm))
            Text(stringResource(Res.string.privacy_idle_hint), style = BrainType.meta, color = BrainTheme.colors.t3, modifier = Modifier.padding(top = Space.xs))
        }
        if (screenshots != null) {
            val allowed by screenshots.allowed.collectAsState()
            Row(Modifier.fillMaxWidth().padding(top = Space.md), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.privacy_screenshots_toggle), style = BrainType.body, color = BrainTheme.colors.t1, modifier = Modifier.weight(1f))
                Switch(checked = allowed, onCheckedChange = screenshots::setAllowed)
            }
            Text(stringResource(Res.string.privacy_screenshots_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
        }
    }
}

/** «New mail»: the push alert and the periodic check, both opt-out-able here. What they do is the host's (see [MailAlerts]). */
@Composable
internal fun NewMailSettings(alerts: MailAlerts) {
    val colors = BrainTheme.colors
    val pushOn by alerts.pushOn.collectAsState()
    val status by alerts.pushStatus.collectAsState()
    val syncOn by alerts.syncOn.collectAsState()
    val blocked by alerts.permissionBlocked.collectAsState()
    val previewOn by alerts.previewOn.collectAsState()
    androidx.compose.runtime.LaunchedEffect(alerts) { alerts.refresh() }
    Column(Modifier.fillMaxWidth().padding(top = Space.md)) {
        Section(stringResource(Res.string.alerts_title))
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.alerts_push), style = BrainType.body, color = colors.t1, modifier = Modifier.weight(1f))
            Switch(checked = pushOn, onCheckedChange = alerts::setPush)
        }
        Text(stringResource(Res.string.alerts_push_hint), style = BrainType.meta, color = colors.t3)
        val line = when (status) {
            MailAlertStatus.OK -> Res.string.alerts_status_ok
            MailAlertStatus.PENDING -> Res.string.alerts_status_pending
            MailAlertStatus.NO_DISTRIBUTOR -> Res.string.alerts_status_no_distributor
            MailAlertStatus.DENIED -> Res.string.alerts_status_denied
            MailAlertStatus.ERROR -> Res.string.alerts_status_error
            MailAlertStatus.NONE -> null
        }
        if (pushOn && line != null) Text(stringResource(line), style = BrainType.meta, color = colors.t2, modifier = Modifier.padding(top = Space.xs))
        if (blocked && !pushOn) {
            Text(stringResource(Res.string.alerts_blocked), style = BrainType.meta, color = colors.t2, modifier = Modifier.padding(top = Space.xs))
            OutlinedButton(onClick = alerts::openNotificationSettings, modifier = Modifier.padding(top = Space.xs)) {
                Text(stringResource(Res.string.alerts_blocked_open))
            }
        }
        Row(Modifier.fillMaxWidth().padding(top = Space.md), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.alerts_preview), style = BrainType.body, color = colors.t1, modifier = Modifier.weight(1f))
            Switch(checked = previewOn, onCheckedChange = alerts::setPreview)
        }
        Text(stringResource(Res.string.alerts_preview_hint), style = BrainType.meta, color = colors.t3)
        OutlinedButton(onClick = alerts::openNotificationSettings, modifier = Modifier.padding(top = Space.xs)) {
            Text(stringResource(Res.string.alerts_per_mailbox))
        }
        Row(Modifier.fillMaxWidth().padding(top = Space.md), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.alerts_sync), style = BrainType.body, color = colors.t1, modifier = Modifier.weight(1f))
            Switch(checked = syncOn, onCheckedChange = alerts::setSync)
        }
        Text(stringResource(Res.string.alerts_sync_hint_fallback), style = BrainType.meta, color = colors.t3)
    }
}
