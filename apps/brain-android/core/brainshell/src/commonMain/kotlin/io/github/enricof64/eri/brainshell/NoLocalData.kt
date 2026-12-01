// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.shared.profile.Profile

/** ERI Brain on iOS keeps nothing of the account on the phone besides the profile: logging out loses no work. */
object NoLocalDataLogoutHooks : LogoutHooks {
    override suspend fun unsynced(profile: Profile): Int = 0
    override suspend fun syncNow(profile: Profile): Int = 0
    override val canKeepLocal: Boolean = false
    override suspend fun cleanup(profile: Profile, keepLocal: Boolean) = Unit
}
