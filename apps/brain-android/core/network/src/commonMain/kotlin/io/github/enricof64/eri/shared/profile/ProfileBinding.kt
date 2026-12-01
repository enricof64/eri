// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.profile

import io.github.enricof64.eri.shared.net.normalizeServerUrl

/**
 * Which profile a piece of background work belongs to (multi-user audit,
 * finding 20). Two people's profiles can live on one phone (Alice helping
 * Bob set theirs up), so work that started for one profile must never run
 * with another one's token — and "the active profile" is only the profile
 * the UI shows, never a fallback for work that has an owner.
 *
 * Pure rules, unit-tested; the apps call them with their [ProfilesState].
 */
object ProfileBinding {
    /** Exactly [profileId], or null (null id, or the profile was removed). Never the active one. */
    fun exact(state: ProfilesState, profileId: String?): Profile? =
        profileId?.let { id -> state.profiles.firstOrNull { it.id == id } }

    /**
     * The owner of work saved BEFORE it carried a profile id (an old offline
     * queue item, a calls setting never bound): it can only be the sole profile
     * of the phone. With two or more profiles nobody can tell, so null (the
     * caller drops or pauses the work instead of guessing).
     */
    fun legacyOwner(state: ProfilesState): Profile? = state.profiles.singleOrNull()

    /** [exact] when [profileId] is set, else [legacyOwner]. */
    fun ownerOf(state: ProfilesState, profileId: String?): Profile? =
        if (profileId != null) exact(state, profileId) else legacyOwner(state)

    /**
     * The profile of THIS app that matches another app's profile (ERI Chat asks
     * Second Brain for its brain cache; each app has its own profile ids, so
     * the match is by user): the same user id (case-insensitive), preferring
     * the one on the same server (LAN and public addresses of one server both
     * count, the user is what matters). Profiles not verified yet (no user id)
     * never match. Without a user (an older ERI Chat) only [legacyOwner] answers.
     *
     * With SEVERAL profiles of that user, only the one on the caller's server
     * answers: none on it means two independent instances that both have an
     * «alice», and handing out either cache would cross accounts (report-2 #4).
     * A single profile still answers on another address (LAN vs public of one
     * server), as before.
     */
    fun matching(state: ProfilesState, serverUrl: String?, userId: String?): Profile? {
        if (userId.isNullOrBlank()) return if (serverUrl.isNullOrBlank()) legacyOwner(state) else null
        val same = state.profiles.filter { it.userId != null && it.userId.equals(userId.trim(), ignoreCase = true) }
        if (same.size <= 1) return same.firstOrNull()
        if (serverUrl.isNullOrBlank()) return null
        val server = sameServer(serverUrl)
        return same.firstOrNull { sameServer(it.serverUrl) == server }
    }

    private fun sameServer(url: String): String =
        runCatching { normalizeServerUrl(url) }.getOrDefault(url.trim()).lowercase()
}
