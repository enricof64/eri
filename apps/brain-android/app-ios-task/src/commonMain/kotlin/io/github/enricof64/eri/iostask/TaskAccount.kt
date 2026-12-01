// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.iostask

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.core.onboarding.generated.resources.Res
import io.github.enricof64.eri.core.onboarding.generated.resources.account_logout_body_generic
import io.github.enricof64.eri.ui.account.AccountDialogs
import io.github.enricof64.eri.ui.account.AccountSection
import io.github.enricof64.eri.ui.account.AccountViewModel
import org.jetbrains.compose.resources.stringResource

/**
 * What signing out of ERI Task on iOS loses and how it is handled (as Android's `TasksApplication.logoutHooks`): unsynced
 * tasks are never deleted without asking, and the phone keeps nothing of an account that signed out ([canKeepLocal] false).
 * The platform part (the store and the files) comes in as functions.
 */
internal class TaskLogoutHooks(
    private val unsyncedOf: suspend (Profile) -> Int,
    private val syncOf: suspend (Profile) -> Int,
    private val cleanupOf: suspend (Profile) -> Unit,
) : LogoutHooks {
    override val canKeepLocal: Boolean = false
    override suspend fun unsynced(profile: Profile): Int = unsyncedOf(profile)
    override suspend fun syncNow(profile: Profile): Int = syncOf(profile)
    override suspend fun cleanup(profile: Profile, keepLocal: Boolean) = cleanupOf(profile)
}

/** The account card of Settings (who is signed in, change token, sign out, switch or remove a profile): the shared one. */
@Composable
internal fun TaskAccountCard(accounts: AccountManager, hooks: LogoutHooks) {
    val vm = remember(accounts) { AccountViewModel(accounts, hooks) }
    AccountSection(vm, online = true)
    // Without the dialogs host, «Esci» and «Cambia token» opened a dialog nobody drew: the buttons did nothing.
    AccountDialogs(vm, secondBrainPackage = null, logoutBody = stringResource(Res.string.account_logout_body_generic))
}
