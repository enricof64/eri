// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.places

import android.content.Context
import android.content.SharedPreferences
import androidx.core.content.edit
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.places.FenceState
import io.github.enricof64.eri.shared.places.GeofenceList
import io.github.enricof64.eri.shared.places.PlacesStore
import kotlinx.serialization.builtins.MapSerializer
import kotlinx.serialization.builtins.serializer
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * «Luoghi e tempi» on this phone (SPEC brain-assist §176.2): the switch, the
 * bound profile, the places the server asked to watch and, per place, inside
 * or not. NO position is ever stored: the fixes are evaluated and dropped.
 * Off by default; turned on from Profili → Luoghi e tempi, with the
 * «Sempre» location permission explained first.
 */
class PlacesSettings private constructor(context: Context) : PlacesStore {
    private val prefs: SharedPreferences = context.applicationContext.getSharedPreferences("brain_places", Context.MODE_PRIVATE)
    private val _changes = MutableStateFlow(0L)
    val changes: StateFlow<Long> = _changes.asStateFlow()

    private fun bump() { _changes.value = _changes.value + 1 }

    var enabled: Boolean
        get() = prefs.getBoolean("enabled", false)
        set(v) { prefs.edit { putBoolean("enabled", v) }; bump() }

    /** Profile whose server gets the transitions; bound when turned on. */
    var profileId: String?
        get() = prefs.getString("profile_id", null)
        set(v) { prefs.edit { putString("profile_id", v) }; bump() }

    var lastSyncMs: Long
        get() = prefs.getLong("last_sync", 0L)
        set(v) { prefs.edit { putLong("last_sync", v) }; bump() }

    var lastError: String?
        get() = prefs.getString("last_error", null)
        set(v) { prefs.edit { putString("last_error", v) }; bump() }

    /** Transitions sent today (shown in the card: the battery/noise measure on the phone). */
    var sentToday: Int
        get() = if (prefs.getLong("sent_day", 0L) == today()) prefs.getInt("sent_n", 0) else 0
        set(v) { prefs.edit { putLong("sent_day", today()); putInt("sent_n", v) }; bump() }

    private fun today(): Long = System.currentTimeMillis() / 86_400_000L

    override var fences: GeofenceList
        get() = prefs.getString("fences", null)?.let { runCatching { BrainJson.decodeFromString(GeofenceList.serializer(), it) }.getOrNull() }
            ?: GeofenceList()
        set(v) { prefs.edit { putString("fences", BrainJson.encodeToString(GeofenceList.serializer(), v)) }; bump() }

    override var state: Map<String, FenceState>
        get() = prefs.getString("state", null)?.let { runCatching { BrainJson.decodeFromString(STATE, it) }.getOrNull() } ?: emptyMap()
        set(v) { prefs.edit { putString("state", BrainJson.encodeToString(STATE, v)) } }

    /** Everything this profile left on the phone (profile removed, feature off). */
    fun clear() {
        prefs.edit { remove("fences"); remove("state"); remove("last_sync"); remove("last_error") }
        bump()
    }

    companion object {
        private val STATE = MapSerializer(String.serializer(), FenceState.serializer())

        @Volatile private var instance: PlacesSettings? = null

        fun get(context: Context): PlacesSettings =
            instance ?: synchronized(this) { instance ?: PlacesSettings(context).also { instance = it } }
    }
}
