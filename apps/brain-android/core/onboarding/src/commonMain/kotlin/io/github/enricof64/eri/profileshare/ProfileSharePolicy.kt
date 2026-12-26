// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.profileshare

import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.shared.profile.ProfileInvites

// The pure part of profile sharing between OUR apps (Android only: needs the signature permission;
// the iOS apps have no such channel until the paid developer program gives them a Keychain access group).

object ProfileShareContract {
    const val ACTION = "io.github.enricof64.eri.action.SHARE_PROFILE"
    const val EXTRA_SERVER = "io.github.enricof64.eri.extra.SERVER"
    const val EXTRA_TOKEN = "io.github.enricof64.eri.extra.TOKEN"
    const val EXTRA_NAME = "io.github.enricof64.eri.extra.PROFILE_NAME"
}

/** What the sharing side does with a request. */
sealed interface ShareDecision {
    data class AskUser(val callerPackage: String) : ShareDecision
    data class Refuse(val reason: RefuseReason) : ShareDecision
}

enum class RefuseReason { UNKNOWN_CALLER, SELF, FOREIGN_SIGNATURE, NO_PROFILE }

/** The sharing rule, pure so that it is unit-tested. */
object ProfileSharePolicy {
    fun decide(callerPackage: String?, ownPackage: String, sameSignature: Boolean, hasProfile: Boolean): ShareDecision = when {
        // Without startActivityForResult nobody would receive the result, and we could not know who asks.
        callerPackage.isNullOrBlank() -> ShareDecision.Refuse(RefuseReason.UNKNOWN_CALLER)
        callerPackage == ownPackage -> ShareDecision.Refuse(RefuseReason.SELF)
        !sameSignature -> ShareDecision.Refuse(RefuseReason.FOREIGN_SIGNATURE)
        !hasProfile -> ShareDecision.Refuse(RefuseReason.NO_PROFILE)
        else -> ShareDecision.AskUser(callerPackage)
    }

    /** The answer's extras: exactly what an invite carries, nothing else. */
    fun resultExtras(server: String, token: String, name: String?): Map<String, String> = buildMap {
        put(ProfileShareContract.EXTRA_SERVER, server)
        put(ProfileShareContract.EXTRA_TOKEN, token)
        name?.let { put(ProfileShareContract.EXTRA_NAME, it) }
    }

    /** Reads an answer with the same validation as a QR invite; null if missing or invalid. */
    fun parseResult(extra: (String) -> String?): ProfileInvite? {
        val server = extra(ProfileShareContract.EXTRA_SERVER) ?: return null
        val token = extra(ProfileShareContract.EXTRA_TOKEN) ?: return null
        val uri = ProfileInvites.toUri(ProfileInvite(server, token, extra(ProfileShareContract.EXTRA_NAME)))
        // Shared by Second Brain, not scanned: not a deprecated QR.
        return (ProfileInvites.parse(uri) as? InviteParse.Ok)?.invite?.takeIf { it.pairingCode == null }?.copy(legacyQr = false, shared = true)
    }
}
