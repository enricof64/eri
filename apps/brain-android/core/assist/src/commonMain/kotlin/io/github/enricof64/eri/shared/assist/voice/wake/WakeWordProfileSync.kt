// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.wake

import io.github.enricof64.eri.shared.net.WakeWordSpecWire

/** The wake-word half could not be written because another device wrote first (412 `voice_profile.version`). */
class VersionConflict : Exception("the voice profile changed on another device")

/** What the server holds for the wake-word half. */
sealed interface RemoteWake {
    /** The document changed: [wake] is its wake-word half (null = none), [version] its counter. */
    data class Doc(val version: Long, val wake: WakeWordProfile?) : RemoteWake
    data class NotModified(val version: Long) : RemoteWake
    /** Nothing stored; the counter still goes up after a delete, so a higher one than ours means «deleted elsewhere». */
    data class None(val version: Long) : RemoteWake
}

/**
 * The server side of the wake-word profile, as the apps see it: the wake-word half of
 * `GET|PUT /v1/me/voice-profile` (docs/dev/voice-profile.md). Only that half is ever written; the
 * speaker half is not touched. The real one wraps `SectionsApi`; the tests use a fake.
 */
interface WakeWordRemote {
    /** [since]: the version this device has; the server answers NotModified when it has not moved. */
    suspend fun fetch(since: Long?): RemoteWake
    /** Replaces the half; [ifMatch] = the version this write is based on (null = unconditional). Returns the new version. */
    suspend fun put(profile: WakeWordProfile, ifMatch: Long?): Long
    /** Removes the half (the speaker half stays). Returns the new version. */
    suspend fun clear(ifMatch: Long?): Long
    /** The server's keyword spec for the person's assistant name (`GET /v1/me/wake-word`); no biometric data involved. */
    suspend fun spec(): WakeWordSpecWire?
}

/** No server: everything stays on the phone and the sync switch is not offered. */
object LocalOnlyRemote : WakeWordRemote {
    override suspend fun fetch(since: Long?): RemoteWake = RemoteWake.None(0)
    override suspend fun put(profile: WakeWordProfile, ifMatch: Long?): Long = 0
    override suspend fun clear(ifMatch: Long?): Long = 0
    override suspend fun spec(): WakeWordSpecWire? = null
}

/** The phone's own copy plus the flags that survive a restart. */
interface WakeWordStore {
    fun load(): WakeWordProfile?
    fun save(profile: WakeWordProfile)
    fun clear()
    var pendingDelete: Boolean
    var pendingUpload: Boolean
    /** A copy may exist on the server (an upload succeeded or was attempted). */
    var everUploaded: Boolean
    /** The server's document version this phone last saw (0 = never). */
    var knownVersion: Long
}

/**
 * Keeps the person's wake-word profile in step across their devices, only when they opted in
 * ([optIn], default off). With opt-in off nothing leaves the phone. Rules:
 * - writes carry `If-Match` with the last version seen; on a conflict the newer enrolment (by its consent
 *   time) wins: ours is re-sent once on the fresh version, theirs replaces ours;
 * - [pull] asks with `since=<known version>`: 304 costs nothing, a changed document is adopted, a counter that
 *   moved on with no wake-word half means it was deleted elsewhere and the local copy goes too;
 * - deleting always reaches the server if a copy might be there; a failed delete is remembered and retried
 *   before any pull, so a deleted profile never comes back.
 */
class WakeWordProfileSync(
    private val store: WakeWordStore,
    private val remote: WakeWordRemote,
    private val optIn: () -> Boolean,
) {
    enum class Outcome { LOCAL_ONLY, UPLOADED, DOWNLOADED, REMOVED, NOTHING, OFFLINE }

    suspend fun save(profile: WakeWordProfile): Outcome {
        store.save(profile)
        if (!optIn()) return Outcome.LOCAL_ONLY
        return upload(profile)
    }

    private suspend fun upload(profile: WakeWordProfile): Outcome = try {
        store.everUploaded = true
        try {
            store.knownVersion = remote.put(profile, store.knownVersion.takeIf { it > 0 })
            store.pendingUpload = false
            Outcome.UPLOADED
        } catch (e: VersionConflict) {
            resolveConflict(profile)
        }
    } catch (e: Exception) {
        store.pendingUpload = true
        Outcome.OFFLINE
    }

    private suspend fun resolveConflict(mine: WakeWordProfile): Outcome {
        when (val r = remote.fetch(null)) {
            is RemoteWake.Doc -> {
                store.knownVersion = r.version
                val theirs = r.wake
                if (theirs != null && theirs.enrolledAt > mine.enrolledAt) {
                    store.save(theirs); store.pendingUpload = false
                    return Outcome.DOWNLOADED
                }
            }
            is RemoteWake.None -> store.knownVersion = r.version
            is RemoteWake.NotModified -> Unit
        }
        store.knownVersion = remote.put(mine, store.knownVersion.takeIf { it > 0 })
        store.pendingUpload = false
        return Outcome.UPLOADED
    }

    /** Deletes here and, if opted in or an upload ever happened/was pending, on the server. */
    suspend fun delete(): Outcome {
        store.clear()
        store.pendingUpload = false
        // Never opted in and never uploaded: there is nothing on the server and nothing leaves the phone.
        if (!optIn() && !store.everUploaded) return Outcome.NOTHING
        store.pendingDelete = true
        return pushDelete()
    }

    private suspend fun pushDelete(): Outcome = try {
        // unconditional: a delete is final whatever the version
        store.knownVersion = remote.clear(null)
        store.pendingDelete = false
        store.everUploaded = false
        Outcome.NOTHING
    } catch (e: Exception) {
        Outcome.OFFLINE
    }

    /** At start, after login and on a timer: retry what was pending, then follow the server. */
    suspend fun pull(): Outcome {
        if (store.pendingDelete && pushDelete() == Outcome.OFFLINE) return Outcome.OFFLINE
        if (!optIn()) return Outcome.LOCAL_ONLY
        return try {
            val local = store.load()
            if (local != null && store.pendingUpload) return upload(local)
            when (val r = remote.fetch(store.knownVersion.takeIf { it > 0 })) {
                is RemoteWake.NotModified -> Outcome.NOTHING
                is RemoteWake.None -> {
                    // a counter that is not ours any more: it moved past it (deleted on another device) or went BACK
                    // (the server's data was erased and the counter reset): either way what we uploaded is gone
                    val moved = r.version != store.knownVersion
                    store.knownVersion = r.version
                    // deleted elsewhere: drop the local copy
                    if (local != null && moved && store.everUploaded) { store.clear(); store.everUploaded = false; Outcome.REMOVED }
                    else Outcome.NOTHING
                }
                is RemoteWake.Doc -> {
                    store.knownVersion = r.version
                    val theirs = r.wake
                    when {
                        theirs == null -> if (local != null && store.everUploaded) { store.clear(); store.everUploaded = false; Outcome.REMOVED } else Outcome.NOTHING
                        local == null || theirs.enrolledAt > local.enrolledAt -> { store.save(theirs); store.everUploaded = true; Outcome.DOWNLOADED }
                        else -> Outcome.NOTHING
                    }
                }
            }
        } catch (e: Exception) {
            Outcome.OFFLINE
        }
    }
}
