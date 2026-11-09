package io.github.enricof64.eri.notes.ui

import android.text.format.DateUtils
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.CloudSync
import androidx.compose.material.icons.rounded.Palette
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material.icons.rounded.Sync
import androidx.compose.material.icons.rounded.TextFields
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.notes.NotesContainer
import io.github.enricof64.eri.notes.NotesPrefs
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.notes.TextSize
import io.github.enricof64.eri.notes.sync.SyncCoordinator
import io.github.enricof64.eri.notes.sync.SyncStatus
import io.github.enricof64.eri.shared.notes.NotesStatus
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.ui.account.AccountSection
import io.github.enricof64.eri.ui.account.AccountViewModel
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.ThemeMode
import io.github.enricof64.eri.ui.theme.ThemeSettings
import kotlinx.coroutines.launch

/**
 * Settings (redesign v1): one card with Sincronizzazione (Nextcloud Notes),
 * Tema, Dimensione testo and ERI — a row opens its controls in place — then
 * the account (profile, token, log out) as before.
 */
@Composable
fun SettingsScreen(
    app: NotesContainer,
    profile: Profile,
    account: AccountViewModel,
    sync: SyncCoordinator,
    status: SyncStatus,
    online: Boolean,
    onBack: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    var server by remember { mutableStateOf<NotesStatus?>(null) }
    LaunchedEffect(profile.id, online) {
        sync.refresh()
        if (online) server = runCatching { app.repository.notes().status() }.getOrNull()
    }
    val ctx = LocalContext.current
    val theme by ThemeSettings.mode(ctx).collectAsStateWithLifecycle()
    val size by NotesPrefs.textSize(ctx).collectAsStateWithLifecycle()
    val eri by NotesPrefs.eriReadsNotes(ctx).collectAsStateWithLifecycle()
    SettingsContent(
        status = status,
        online = online,
        problem = problem(status, server),
        theme = theme ?: ThemeMode.SYSTEM,
        textSize = size ?: TextSize.NORMAL,
        eriReads = eri != false,
        nowSeconds = System.currentTimeMillis() / 1000,
        onBack = onBack,
        onSyncNow = { scope.launch { sync.syncNow(force = true) } },
        onTheme = { ThemeSettings.set(ctx, it) },
        onTextSize = { NotesPrefs.setTextSize(ctx, it) },
        onEri = { NotesPrefs.setEriReadsNotes(ctx, it) },
        notifications = {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                NotificationsSection()
                // SPEC brain-assist §188.1: the person's notification channels, the same as on the web
                io.github.enricof64.eri.ui.prefs.NotifyPrefsCard(app.profiles, app.http)
            }
        },
        account = {
            // Profile, server, token prefix, connection; change token, log out (core:onboarding, shared with ERI Chat).
            AccountSection(account, online, lastSyncAt = status.lastSyncAt?.let { it * 1000 })
        },
    )
}

@Composable
internal fun SettingsContent(
    status: SyncStatus,
    online: Boolean,
    problem: String?,
    theme: ThemeMode,
    textSize: TextSize,
    eriReads: Boolean,
    nowSeconds: Long,
    onBack: () -> Unit,
    onSyncNow: () -> Unit,
    onTheme: (ThemeMode) -> Unit,
    onTextSize: (TextSize) -> Unit,
    onEri: (Boolean) -> Unit,
    account: @Composable () -> Unit,
    initiallyOpen: String? = null,
    /** SPEC §185: ERI Note's own push (the same section as ERI Chat's and ERI Task's). */
    notifications: (@Composable () -> Unit)? = null,
) {
    val c = BrainTheme.colors
    var open by rememberSaveable { mutableStateOf(initiallyOpen) }
    fun toggle(k: String) { open = if (open == k) null else k }
    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding().verticalScroll(rememberScrollState()).navigationBarsPadding()) {
        Row(Modifier.height(56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(R.string.back), tint = c.t1, modifier = Modifier.size(22.dp)) }
        }
        Text(stringResource(R.string.settings), style = BrainType.screenTitle, color = c.t1,
            modifier = Modifier.padding(start = 20.dp, end = 20.dp, top = 2.dp, bottom = 16.dp))
        val shape = RoundedCornerShape(22.dp)
        Column(Modifier.padding(horizontal = 16.dp).fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).padding(horizontal = 16.dp, vertical = 4.dp)) {
            // Sincronizzazione
            val last = status.lastSyncAt
            val syncSub = when {
                status.running -> stringResource(R.string.syncing)
                problem != null -> problem
                !online -> stringResource(R.string.sync_sub_offline)
                last != null -> stringResource(R.string.sync_sub,
                    DateUtils.getRelativeTimeSpanString(last * 1000, nowSeconds * 1000, DateUtils.MINUTE_IN_MILLIS).toString())
                else -> stringResource(R.string.never_synced)
            }
            SettingRow(Icons.Rounded.CloudSync, stringResource(R.string.sync), syncSub, divider = true, onClick = { toggle("sync") },
                expanded = open == "sync") {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(stringResource(R.string.pending_count, status.pending), style = BrainType.bodySmall, color = c.t2)
                    if (status.conflicts > 0) Text(stringResource(R.string.conflicts_count, status.conflicts), style = BrainType.bodySmall, color = c.rose)
                    if (!online) Text(stringResource(R.string.offline_hint), style = BrainType.meta, color = c.t3)
                    Text(stringResource(R.string.sync_model), style = BrainType.meta, color = c.t3)
                    Row(Modifier.padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        BrainButton(stringResource(R.string.sync_now), onClick = onSyncNow, icon = Icons.Rounded.Sync, enabled = !status.running)
                        if (status.running) CircularProgressIndicator(Modifier.size(18.dp), color = c.t2, strokeWidth = 2.dp)
                    }
                }
            }
            // Tema (core:designsystem ThemeSettings, from #202)
            val themes = listOf(stringResource(R.string.theme_system), stringResource(R.string.theme_light), stringResource(R.string.theme_dark))
            SettingRow(Icons.Rounded.Palette, stringResource(R.string.theme), when (theme) {
                ThemeMode.SYSTEM -> stringResource(R.string.theme_sub_system)
                else -> themes[theme.ordinal]
            }, divider = true, onClick = { toggle("theme") }, expanded = open == "theme") {
                BrainSegmented(themes, theme.ordinal, onSelect = { onTheme(ThemeMode.entries[it]) })
            }
            val sizes = listOf(stringResource(R.string.text_small), stringResource(R.string.text_normal), stringResource(R.string.text_large))
            SettingRow(Icons.Rounded.TextFields, stringResource(R.string.text_size), sizes[textSize.ordinal], divider = true,
                onClick = { toggle("size") }, expanded = open == "size") {
                BrainSegmented(sizes, textSize.ordinal, onSelect = { onTextSize(TextSize.entries[it]) })
            }
            SettingRow(Icons.Rounded.Psychology, stringResource(R.string.eri_setting),
                stringResource(if (eriReads) R.string.eri_setting_on else R.string.eri_setting_off), divider = false,
                onClick = { onEri(!eriReads) }, trailing = { BrainSwitch(eriReads, onCheckedChange = onEri) })
        }
        notifications?.let { n -> Box(Modifier.padding(start = 16.dp, end = 16.dp, top = 16.dp)) { n() } }
        Box(Modifier.padding(16.dp)) { account() }
    }
}

/** A row of the settings card: 20 dp icon (t2), 14.5 title, 12.5 sub (t3); [content] opens below it. */
@Composable
private fun SettingRow(
    icon: ImageVector,
    title: String,
    sub: String,
    divider: Boolean,
    onClick: () -> Unit,
    expanded: Boolean = false,
    trailing: (@Composable () -> Unit)? = null,
    content: (@Composable () -> Unit)? = null,
) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = onClick).padding(vertical = 13.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Icon(icon, null, tint = c.t2, modifier = Modifier.size(20.dp))
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(title, style = BrainType.body.copy(fontSize = 14.5.sp, fontWeight = FontWeight.Medium, lineHeight = 17.sp), color = c.t1)
                Text(sub, style = BrainType.meta, color = c.t3)
            }
            trailing?.invoke()
        }
        if (content != null) {
            AnimatedVisibility(expanded) { Box(Modifier.padding(start = 32.dp, bottom = 14.dp)) { content() } }
        }
        if (divider) Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
    }
}

@Composable
private fun problem(status: SyncStatus, server: NotesStatus?): String? {
    val error = status.error   // a local: SyncStatus lives in :core:sync, no smart cast across modules
    return when {
        server?.configured == false && server.reason == "shared_account" -> stringResource(R.string.error_shared_account)
        server?.configured == false -> stringResource(R.string.error_not_linked)
        error == null -> null
        error == "notes.not_configured" -> stringResource(R.string.error_not_linked)
        error == "notes.unavailable" -> stringResource(R.string.error_unavailable)
        error.startsWith("auth.") || error == "no_token" -> stringResource(R.string.error_auth)
        else -> stringResource(R.string.error_generic, error)
    }
}
