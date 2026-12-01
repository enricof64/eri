// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ioschat

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.chatui.resources.logout_body
import io.github.enricof64.eri.ui.account.AccountDialogs
import io.github.enricof64.eri.ui.account.AccountSection
import io.github.enricof64.eri.ui.account.AccountViewModel
import org.jetbrains.compose.resources.stringResource

/** ERI Chat on iOS keeps nothing of the account on the phone besides the profile: signing out loses no work. */
internal object ChatNoLocalDataLogoutHooks : LogoutHooks {
    override suspend fun unsynced(profile: Profile): Int = 0
    override suspend fun syncNow(profile: Profile): Int = 0
    override val canKeepLocal: Boolean = false
    override suspend fun cleanup(profile: Profile, keepLocal: Boolean) = Unit
}

/** The account card of the Settings page (who is signed in, change token, sign out, switch or remove a profile): the shared one. */
@Composable
internal fun ChatAccountCard(accounts: AccountManager) {
    val vm = remember(accounts) { AccountViewModel(accounts, ChatNoLocalDataLogoutHooks) }
    AccountSection(vm, online = true)
    // Without the dialogs host, «Esci» and «Cambia token» opened a dialog nobody drew: the buttons did nothing.
    AccountDialogs(vm, secondBrainPackage = null, logoutBody = stringResource(io.github.enricof64.eri.chatui.resources.Res.string.logout_body))
}
