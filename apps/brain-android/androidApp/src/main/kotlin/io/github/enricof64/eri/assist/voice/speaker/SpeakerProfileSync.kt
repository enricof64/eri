// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice.speaker

import android.util.Log
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerProfile
import io.github.enricof64.eri.shared.assist.voice.speaker.SyncOutcome
import io.github.enricof64.eri.shared.assist.voice.speaker.VoiceProfileRemote
import io.github.enricof64.eri.shared.assist.voice.speaker.VoiceProfileSync
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.net.VoiceProfileWire
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * Keeps this phone's voice profile in step with the person's one profile on their ERI server (SPEC §850.6).
 * The profile is the same on every device: it is uploaded (encrypted at rest on the server, embeddings only)
 * after an enrollment, downloaded on a new device or login, and cached locally, so everything works offline.
 * The server only ever serves the signed-in user's own profile.
 *
 * A deletion that could not reach the server is remembered (`pending_delete`) and retried before any pull,
 * so a deleted profile never comes back from the server onto this or another device.
 */
class SpeakerProfileSync(
    private val sv: SpeakerVoice,
    private val scope: CoroutineScope,
    private val prefs: android.content.SharedPreferences,
    /** The signed-in profile's API client, or null when signed out. */
    private val api: suspend () -> SectionsApi?,
) {
    enum class State { IDLE, SYNCING, OK, OFFLINE, MODEL_MISMATCH }

    private val _state = MutableStateFlow(State.IDLE)
    val state: StateFlow<State> = _state.asStateFlow()
    private val lock = Mutex()

    private fun remote(a: SectionsApi) = object : VoiceProfileRemote {
        override suspend fun get(): VoiceProfileWire? = a.voiceProfile()?.profile
        override suspend fun put(profile: VoiceProfileWire, replace: Boolean): VoiceProfileWire = a.putVoiceProfile(profile, replace).profile
        override suspend fun delete() { a.deleteVoiceProfile() }
    }

    /** New device, new login, app start, card opened. Safe to call any time; a no-op when signed out. */
    fun pullAsync() { scope.launch { pull() } }

    suspend fun pull() = lock.withLock {
        val a = api() ?: return@withLock
        _state.value = State.SYNCING
        if (prefs.getBoolean(PENDING_DELETE, false) && !retryDelete(a)) return@withLock
        val out = VoiceProfileSync.pull(remote(a), sv.profile.value, sv.userId(), SpeakerModel.ID, sv.shared.value,
            hadSynced = prefs.getBoolean(SYNCED, false))
        apply(out)
    }

    /** After an enrollment step (or a deleted language, [replace]): upload and adopt the merged result. */
    fun pushAsync(profile: SpeakerProfile, replace: Boolean = false) {
        if (!sv.shared.value) return
        scope.launch {
            lock.withLock {
                val a = api() ?: run { _state.value = State.OFFLINE; return@withLock }
                _state.value = State.SYNCING
                apply(markSynced(VoiceProfileSync.push(remote(a), profile, sv.userId(), replace)))
            }
        }
    }

    /** The person agrees to share a profile that so far lived only on this phone: upload and merge with the server's. */
    fun shareExistingAsync() {
        sv.setShared(true)
        scope.launch {
            lock.withLock {
                val a = api() ?: run { _state.value = State.OFFLINE; return@withLock }
                _state.value = State.SYNCING
                val local = sv.profile.value
                if (local != null) apply(markSynced(VoiceProfileSync.push(remote(a), local, sv.userId()))) else apply(VoiceProfileSync.pull(remote(a), null, sv.userId(), SpeakerModel.ID, true))
            }
        }
    }

    /** «Delete everywhere»: the local copy is already gone; the server's goes now, or as soon as it can. */
    fun deleteEverywhereAsync() {
        prefs.edit().putBoolean(PENDING_DELETE, true).apply()
        scope.launch { lock.withLock { api()?.let { retryDelete(it) } ?: run { _state.value = State.OFFLINE } } }
    }

    private suspend fun retryDelete(a: SectionsApi): Boolean =
        when (VoiceProfileSync.deleteEverywhere(remote(a))) {
            is SyncOutcome.Failed -> { _state.value = State.OFFLINE; false }
            else -> { prefs.edit().putBoolean(PENDING_DELETE, false).putBoolean(SYNCED, false).apply(); _state.value = State.IDLE; true }
        }

    /** A push that went through means the server holds this device's profile now. */
    private fun markSynced(out: SyncOutcome): SyncOutcome {
        if (out is SyncOutcome.Unchanged || out is SyncOutcome.Updated) prefs.edit().putBoolean(SYNCED, true).apply()
        return out
    }

    private fun apply(out: SyncOutcome) {
        when (out) {
            SyncOutcome.Unchanged -> _state.value = State.OK
            SyncOutcome.InSync -> { prefs.edit().putBoolean(SYNCED, true).apply(); _state.value = State.OK }
            SyncOutcome.Deleted -> {
                // deleted on the server (another device, or the person's data were erased): nothing is uploaded back
                prefs.edit().putBoolean(SYNCED, false).apply()
                sv.dropLocalCopy()
                _state.value = State.OK
            }
            is SyncOutcome.Updated -> {
                prefs.edit().putBoolean(SYNCED, true).apply()
                sv.adopt(out.profile)
                _state.value = State.OK
                // a new device: the profile is useless without the model (28 MB, respects the Wi-Fi-only setting)
                if (!sv.modelFile.isFile) sv.downloadModel()
            }
            is SyncOutcome.ModelMismatch -> _state.value = State.MODEL_MISMATCH
            is SyncOutcome.Failed -> { Log.w(TAG, "voice profile sync failed"); _state.value = State.OFFLINE }
        }
    }

    private companion object {
        const val TAG = "BrainVoice"
        const val PENDING_DELETE = "pending_delete"
        /** This device has had its profile on the server (an upload or a download went through). */
        const val SYNCED = "synced"
    }
}
