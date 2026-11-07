package io.github.enricof64.eri

import android.content.Context
import io.github.enricof64.eri.calls.CallsCore
import io.github.enricof64.eri.push.PushManager
import io.github.enricof64.eri.security.ApprovalAuth
import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.shared.profile.Profile
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * What removing a profile from Second Brain means on the phone (multi-user
 * audit, finding 20): nothing of it may stay behind for the next person.
 * Its push registration (server first: it needs the token), then the token,
 * then its brain cache, its caller index (and the calls binding, which turns
 * the calls features off), its offline requests and its approval key.
 *
 * Offline requests are not synced first: they are questions to ERI, re-askable;
 * keeping them would mean sending them later with nobody's token.
 */
class ProfileCleanup(private val context: Context, private val app: AppContainer) : LogoutHooks {
    override val canKeepLocal = false

    override suspend fun unsynced(profile: Profile): Int = app.offlineQueue.all().count { it.profileId == profile.id }

    override suspend fun syncNow(profile: Profile): Int = unsynced(profile)

    override suspend fun cleanup(profile: Profile, keepLocal: Boolean) = withContext(Dispatchers.IO) {
        app.brainCache.delete(profile.id)
        app.spaces.forget(profile.id)
        app.workLens.forget(profile.id)
        CallsCore.forgetProfile(context, profile.id)
        io.github.enricof64.eri.places.PlacesCore.forgetProfile(context, profile.id)
        app.offlineQueue.removeProfile(profile.id)
        ApprovalAuth.forget(profile.id)
        Unit
    }

    /** The whole removal, in order. */
    suspend fun remove(profile: Profile) {
        // Prima il server (serve il token del profilo), poi il token.
        runCatching { PushManager.forgetProfile(context, profile) }
        app.profiles.remove(profile.id)
        cleanup(profile, keepLocal = false)
    }
}
