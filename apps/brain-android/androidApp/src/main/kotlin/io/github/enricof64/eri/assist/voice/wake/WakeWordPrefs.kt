// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice.wake

import android.content.SharedPreferences
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordProfile
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordStore
import kotlinx.serialization.json.Json

/** The phone's copy of the wake-word profile (name + numbers only), in app-private preferences. */
class WakeWordPrefs(private val prefs: SharedPreferences) : WakeWordStore {
    private val json = Json { ignoreUnknownKeys = true }

    override fun load(): WakeWordProfile? =
        prefs.getString(KEY, null)?.let { runCatching { json.decodeFromString(WakeWordProfile.serializer(), it) }.getOrNull() }

    override fun save(profile: WakeWordProfile) {
        prefs.edit().putString(KEY, json.encodeToString(WakeWordProfile.serializer(), profile)).apply()
    }

    override fun clear() { prefs.edit().remove(KEY).apply() }

    override var pendingDelete: Boolean
        get() = prefs.getBoolean("pending_delete", false)
        set(v) { prefs.edit().putBoolean("pending_delete", v).apply() }
    override var pendingUpload: Boolean
        get() = prefs.getBoolean("pending_upload", false)
        set(v) { prefs.edit().putBoolean("pending_upload", v).apply() }
    override var everUploaded: Boolean
        get() = prefs.getBoolean("ever_uploaded", false)
        set(v) { prefs.edit().putBoolean("ever_uploaded", v).apply() }

    /** Opt-in to the server copy (default OFF). */
    var optIn: Boolean
        get() = prefs.getBoolean("opt_in", false)
        set(v) { prefs.edit().putBoolean("opt_in", v).apply() }

    private companion object { const val KEY = "profile" }
}
