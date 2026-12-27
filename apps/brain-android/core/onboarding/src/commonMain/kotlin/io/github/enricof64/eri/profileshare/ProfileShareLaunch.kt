// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.profileshare

import io.github.enricof64.eri.shared.profile.ProfileInvite
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/** What came back from ERI Brain: the profile, or null when nothing was shared (refused, closed, not signed in, failed). */
class ProfileAnswer(val invite: ProfileInvite?)

/**
 * A one-slot mailbox for the answer, for hosts that cannot use the Activity Result API (see ProfileImportBridge).
 * It lives outside the composition on purpose: the app lock may remove the sign-in screen while ERI Brain is open,
 * and the answer must still be there when the screen comes back.
 */
class ProfileAnswerSlot {
    private val box = MutableStateFlow<ProfileAnswer?>(null)
    val answer: StateFlow<ProfileAnswer?> = box

    fun post(invite: ProfileInvite?) { box.value = ProfileAnswer(invite) }

    /** Takes the answer out (null when there is none): each answer is delivered once. */
    fun consume(): ProfileAnswer? {
        val a = box.value
        box.value = null
        return a
    }
}

object ProfileShareLaunch {
    /**
     * Runs [start] (the call that opens ERI Brain) and says whether it worked. Starting another app can throw whatever the platform
     * decides (activity not found, permission denied, a host activity that refuses the request code): none of it may reach the
     * caller as a crash, the person just sees "the profile was not shared".
     */
    fun guarded(start: () -> Unit): Boolean = try {
        start()
        true
    } catch (_: Exception) {
        false
    }
}
