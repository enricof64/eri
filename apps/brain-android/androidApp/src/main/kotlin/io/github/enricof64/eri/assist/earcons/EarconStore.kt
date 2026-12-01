// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.earcons

import android.annotation.SuppressLint
import android.content.Context
import android.content.SharedPreferences
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.appsettings.AppSettingsFields
import io.github.enricof64.eri.shared.assist.EarconPack
import io.github.enricof64.eri.shared.assist.EarconsView
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.EarconsApi
import io.github.enricof64.eri.shared.profile.Profile
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.io.File
import java.security.MessageDigest

/**
 * The earcon pack on the phone (SPEC brain-assist §41), per profile:
 *
 * - the server's view (`available`, `enabled`, manifest) and its ETag, in
 *   SharedPreferences: the pill reads them without any network call;
 * - the audio files in `filesDir/earcons/<profile>/`, checked against the
 *   manifest's sha256 (a broken download is never played);
 * - [volume]: this phone's choice, low by default.
 *
 * The pill only ever reads the cache. A sync runs from the settings card and,
 * at most every [SYNC_EVERY_MS], in the background when the pill opens.
 */
class EarconStore private constructor(private val context: Context) {
    private val prefs: SharedPreferences = context.applicationContext.getSharedPreferences("brain_earcons", Context.MODE_PRIVATE)
    private val lock = Mutex()
    private val _changes = MutableStateFlow(0L)
    val changes: StateFlow<Long> = _changes.asStateFlow()
    private fun bump() { _changes.value = _changes.value + 1 }

    /**
     * 0..1, applied on top of the stream volume. The person's choice, on the
     * server since SPEC §182 (`earcon_volume`): a change here is pushed there.
     */
    var volume: Float
        get() = prefs.getFloat("volume", DEFAULT_VOLUME).coerceIn(0f, 1f)
        set(v) {
            prefs.edit { putFloat("volume", v.coerceIn(0f, 1f)) }; bump()
            context.container.appSettings.changed(AppSettingsFields.EARCON_VOLUME)
        }

    /**
     * Silence the cues while the phone is in Do Not Disturb (§41.6), on by
     * default. ERI's spoken answers are not affected. On the server since
     * SPEC §182 (`earcon_mute_in_dnd`).
     */
    var muteInDnd: Boolean
        get() = prefs.getBoolean("mute_in_dnd", true)
        set(v) {
            prefs.edit { putBoolean("mute_in_dnd", v) }; bump()
            context.container.appSettings.changed(AppSettingsFields.EARCON_MUTE_IN_DND)
        }

    /** The fields this phone has a value of its own for (the first sync pushes them). */
    fun localSet(): Set<String> = buildSet {
        if (prefs.contains("volume")) add(AppSettingsFields.EARCON_VOLUME)
        if (prefs.contains("mute_in_dnd")) add(AppSettingsFields.EARCON_MUTE_IN_DND)
    }

    /** The server's values (SPEC §182): written without pushing them back. */
    fun applyServer(volume: Float?, muteInDnd: Boolean?) {
        if (volume == null && muteInDnd == null) return
        prefs.edit {
            volume?.let { putFloat("volume", it.coerceIn(0f, 1f)) }
            muteInDnd?.let { putBoolean("mute_in_dnd", it) }
        }
        bump()
    }

    fun view(profileId: String): EarconsView? = prefs.getString("view_$profileId", null)?.let {
        runCatching { BrainJson.decodeFromString(EarconsView.serializer(), it) }.getOrNull()
    }

    fun dir(profileId: String): File = File(context.filesDir, "earcons/${safe(profileId)}")

    /** The pack to play for [profileId]: available, turned on and fully on disk; else null. */
    fun ready(profileId: String): Ready? {
        val v = view(profileId) ?: return null
        val pack = v.pack ?: return null
        if (!v.available || !v.enabled) return null
        val d = dir(profileId)
        return Ready(pack, d).takeIf { r -> pack.files.isNotEmpty() && pack.files.all { File(d, it.file).isFile } }
    }

    data class Ready(val pack: EarconPack, val dir: File)

    /** Server → phone. Returns the fresh view; throws BrainApiException on network/HTTP errors. */
    suspend fun sync(profile: Profile): EarconsView = lock.withLock {
        val api = api(profile) ?: error("no token for this profile")
        val etag = prefs.getString("etag_${profile.id}", null).takeIf { view(profile.id) != null }
        val got = api.view(etag)
        val v = got.value ?: view(profile.id) ?: EarconsView()
        if (got.value != null) save(profile.id, v, got.etag)
        prefs.edit { putLong("synced_${profile.id}", System.currentTimeMillis()) }
        download(api, profile.id, v)
        bump()
        v
    }

    suspend fun setEnabled(profile: Profile, enabled: Boolean): EarconsView = lock.withLock {
        val api = api(profile) ?: error("no token for this profile")
        val v = api.setEnabled(enabled)
        // the manifest's ETag is no longer valid: the next view() downloads it again
        save(profile.id, v, null)
        download(api, profile.id, v)
        bump()
        v
    }

    /** From the pill: a background sync for the active profile if the last one is old. */
    fun maybeSyncInBackground() {
        val p = context.container.profiles.state.value.active ?: return
        val last = prefs.getLong("synced_${p.id}", 0L)
        // a profile that never had a pack is checked rarely: production stays quiet
        val every = if (view(p.id)?.available == true) SYNC_EVERY_MS else SYNC_UNAVAILABLE_MS
        if (System.currentTimeMillis() - last < every) return
        prefs.edit { putLong("synced_${p.id}", System.currentTimeMillis()) }
        context.container.appScope.launch {
            runCatching { sync(p) }.onFailure { Log.i(TAG, "earcons: sync skipped (${it.message})") }
        }
    }

    private fun save(profileId: String, v: EarconsView, etag: String?) {
        prefs.edit {
            putString("view_$profileId", BrainJson.encodeToString(EarconsView.serializer(), v))
            if (etag != null) putString("etag_$profileId", etag) else remove("etag_$profileId")
        }
    }

    private suspend fun download(api: EarconsApi, profileId: String, v: EarconsView) {
        val d = dir(profileId)
        val pack = v.pack
        if (!v.available || pack == null) {
            // no longer offered to this person: nothing of it stays on the phone
            d.deleteRecursively()
            return
        }
        d.mkdirs()
        val wanted = pack.files.associateBy { it.file }
        d.listFiles()?.forEach { f -> if (f.name !in wanted) f.delete() }
        for (ef in pack.files) {
            val f = File(d, ef.file)
            if (f.isFile && (ef.sha256.isEmpty() || sha256(f.readBytes()) == ef.sha256)) continue
            val bytes = api.file(ef.file).value ?: continue
            if (ef.sha256.isNotEmpty() && sha256(bytes) != ef.sha256) {
                Log.w(TAG, "earcons: ${ef.file} does not match the manifest, not kept")
                continue
            }
            val tmp = File(d, "${ef.file}.part")
            tmp.writeBytes(bytes)
            tmp.renameTo(f)
        }
    }

    private suspend fun api(p: Profile): EarconsApi? {
        val token = context.container.profiles.token(p.id) ?: return null
        return EarconsApi(p.serverUrl, token, context.container.http)
    }

    companion object {
        private const val TAG = "BrainEarcons"
        /** Low by default: a cue is a hint, not an announcement. */
        const val DEFAULT_VOLUME = 0.35f
        private const val SYNC_EVERY_MS = 6 * 60 * 60 * 1000L
        private const val SYNC_UNAVAILABLE_MS = 24 * 60 * 60 * 1000L

        // Only ever built with the application context (get): no Activity can leak.
        @SuppressLint("StaticFieldLeak")
        @Volatile private var instance: EarconStore? = null
        fun get(context: Context): EarconStore =
            instance ?: synchronized(this) { instance ?: EarconStore(context.applicationContext).also { instance = it } }

        private fun safe(id: String) = id.replace(Regex("[^A-Za-z0-9._-]"), "_")

        fun sha256(b: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(b).joinToString("") { "%02x".format(it) }
    }
}
