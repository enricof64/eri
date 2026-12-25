// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.wake

/**
 * The server side of the wake-word profile, as the apps see it. Contract owned by the voice server
 * (`PUT /v1/me/voice-profile`, `GET /v1/me/wake-word`, docs/dev/voice-profile.md); until it lands the apps
 * run on [LocalOnlyRemote] and the tests on a fake.
 */
interface WakeWordRemote {
    suspend fun get(): WakeWordProfile?
    suspend fun put(profile: WakeWordProfile)
    suspend fun delete()
}

/** No server (yet): everything stays on the phone. */
object LocalOnlyRemote : WakeWordRemote {
    override suspend fun get(): WakeWordProfile? = null
    override suspend fun put(profile: WakeWordProfile) = Unit
    override suspend fun delete() = Unit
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
}

/**
 * Keeps the person's wake-word profile in step across their devices, only when they opted in
 * ([optIn], default off). With opt-in off nothing leaves the phone; deleting always reaches the server
 * if a copy might be there (a failed delete is remembered and retried before any pull, so a deleted
 * profile never comes back).
 */
class WakeWordProfileSync(
    private val store: WakeWordStore,
    private val remote: WakeWordRemote,
    private val optIn: () -> Boolean,
) {
    enum class Outcome { LOCAL_ONLY, UPLOADED, DOWNLOADED, NOTHING, OFFLINE }

    suspend fun save(profile: WakeWordProfile): Outcome {
        store.save(profile)
        if (!optIn()) return Outcome.LOCAL_ONLY
        return try {
            store.everUploaded = true
            remote.put(profile)
            store.pendingUpload = false
            Outcome.UPLOADED
        } catch (e: Exception) {
            store.pendingUpload = true
            Outcome.OFFLINE
        }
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
        remote.delete()
        store.pendingDelete = false
        store.everUploaded = false
        Outcome.NOTHING
    } catch (e: Exception) {
        Outcome.OFFLINE
    }

    /** On start and after login: retry what was pending, then adopt the server's profile on a device without one. */
    suspend fun pull(): Outcome {
        if (store.pendingDelete) {
            if (pushDelete() == Outcome.OFFLINE) return Outcome.OFFLINE
        }
        if (!optIn()) return Outcome.LOCAL_ONLY
        return try {
            val local = store.load()
            if (local != null) {
                if (store.pendingUpload) { remote.put(local); store.pendingUpload = false; return Outcome.UPLOADED }
                return Outcome.NOTHING
            }
            val r = remote.get() ?: return Outcome.NOTHING
            if (r.status == TuneStatus.FAILED.name) return Outcome.NOTHING
            store.save(r)
            store.everUploaded = true
            Outcome.DOWNLOADED
        } catch (e: Exception) {
            Outcome.OFFLINE
        }
    }
}
