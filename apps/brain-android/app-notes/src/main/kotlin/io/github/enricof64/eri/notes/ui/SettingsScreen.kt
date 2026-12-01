// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.getValue
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.notes.NotesContainer
import io.github.enricof64.eri.notes.NotesPrefs
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.notes.sync.SyncCoordinator
import io.github.enricof64.eri.notes.sync.SyncStatus
import io.github.enricof64.eri.shared.notes.NotesStatus
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.ui.account.AccountSection
import io.github.enricof64.eri.ui.account.AccountViewModel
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
    NoteSettingsContent(
        status = status,
        online = online,
        problem = problem(status, server),
        now = System.currentTimeMillis() / 1000,
        dates = remember { AndroidNoteDates() },
        theme = theme ?: ThemeMode.SYSTEM,
        textSize = size ?: NoteTextSize.NORMAL,
        eriReads = eri != false,
        justNowSeconds = 0,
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
