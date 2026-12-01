// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.notes.data.NoteStore
import io.github.enricof64.eri.notes.resources.Res
import io.github.enricof64.eri.notes.resources.error_auth
import io.github.enricof64.eri.notes.resources.error_generic
import io.github.enricof64.eri.notes.resources.error_not_linked
import io.github.enricof64.eri.notes.resources.error_shared_account
import io.github.enricof64.eri.notes.resources.error_unavailable
import io.github.enricof64.eri.notes.resources.logout_body
import io.github.enricof64.eri.notes.sync.SyncCoordinator
import io.github.enricof64.eri.shared.notes.NotesStatus
import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.shared.profile.Profile
import org.jetbrains.compose.resources.stringResource

/** Why the notes do not sync, in the terms the person can act on (Android `SettingsScreen.problem`, now shared). */
sealed interface SyncProblem {
    data object NotLinked : SyncProblem
    data object SharedAccount : SyncProblem
    data object Unavailable : SyncProblem
    data object Auth : SyncProblem
    data class Other(val code: String) : SyncProblem

    companion object {
        /** [server] = what `/v1/notes/status` said (null: not asked or unreachable), [error] = the last sync's error code. */
        fun of(error: String?, server: NotesStatus?): SyncProblem? = when {
            server?.configured == false && server.reason == "shared_account" -> SharedAccount
            server?.configured == false -> NotLinked
            error == null -> null
            error == "notes.not_configured" -> NotLinked
            error == "notes.unavailable" -> Unavailable
            error.startsWith("auth.") || error == "no_token" -> Auth
            else -> Other(error)
        }
    }
}

@Composable
internal fun SyncProblem.text(): String = when (this) {
    SyncProblem.NotLinked -> stringResource(Res.string.error_not_linked)
    SyncProblem.SharedAccount -> stringResource(Res.string.error_shared_account)
    SyncProblem.Unavailable -> stringResource(Res.string.error_unavailable)
    SyncProblem.Auth -> stringResource(Res.string.error_auth)
    is SyncProblem.Other -> stringResource(Res.string.error_generic, code)
}

/** What «Log out» says about the notes on this phone (the shared account dialog shows it). */
@Composable
fun notesLogoutBody(): String = stringResource(Res.string.logout_body)

/**
 * What logging out means for ERI Note on iOS (the shared account dialog asks these four things): unsynced notes are counted from
 * the open session, or from the profile's file when it is not the one open; «sync first» only works for the active profile (the
 * sync uses its token); the notes of the profile are deleted with it, because a kept copy would need an index by server and user
 * (Android `KeptNotes`) that iOS does not have yet.
 */
class NotesLogoutHooks(
    private val activeId: () -> String?,
    private val liveStore: (profileId: String) -> NoteStore?,
    private val liveSync: (profileId: String) -> SyncCoordinator?,
    private val unsyncedOnDisk: suspend (profileId: String) -> Int,
    private val deleteLocal: suspend (profileId: String) -> Unit,
) : LogoutHooks {
    override val canKeepLocal: Boolean = false

    override suspend fun unsynced(profile: Profile): Int = liveStore(profile.id)?.dirty()?.size ?: unsyncedOnDisk(profile.id)

    override suspend fun syncNow(profile: Profile): Int {
        if (profile.id == activeId()) liveSync(profile.id)?.syncNow(force = true)
        return unsynced(profile)
    }

    override suspend fun cleanup(profile: Profile, keepLocal: Boolean) {
        liveSync(profile.id)?.stop()
        deleteLocal(profile.id)
    }
}
