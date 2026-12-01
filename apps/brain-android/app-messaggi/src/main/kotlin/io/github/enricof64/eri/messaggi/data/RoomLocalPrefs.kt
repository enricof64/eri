// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.content.Context
import androidx.core.content.edit

/** The Android implementation of [RoomLocalPrefs]: the same `messaggi_room_local` file and keys as before. */
class SharedPreferencesRoomLocalPrefs(context: Context) : RoomLocalPrefs {
    private val prefs = context.applicationContext.getSharedPreferences("messaggi_room_local", Context.MODE_PRIVATE)

    override fun forceChannelFor(roomId: String): Boolean? =
        if (prefs.contains(KEY_FORCE_CHANNEL_PREFIX + roomId)) prefs.getBoolean(KEY_FORCE_CHANNEL_PREFIX + roomId, false) else null

    override fun setForceChannelFor(roomId: String, override: Boolean?) {
        prefs.edit {
            if (override == null) remove(KEY_FORCE_CHANNEL_PREFIX + roomId) else putBoolean(KEY_FORCE_CHANNEL_PREFIX + roomId, override)
        }
    }

    override fun allForceChannelOverrides(): Map<String, Boolean> =
        prefs.all.entries
            .filter { it.key.startsWith(KEY_FORCE_CHANNEL_PREFIX) && it.value is Boolean }
            .associate { it.key.removePrefix(KEY_FORCE_CHANNEL_PREFIX) to (it.value as Boolean) }

    override fun muteExpiryAtFor(roomId: String): Long? {
        val value = prefs.getLong(KEY_MUTE_EXPIRY_PREFIX + roomId, NO_EXPIRY)
        return value.takeIf { it != NO_EXPIRY }
    }

    override fun setMuteExpiryAtFor(roomId: String, expiryAtMillis: Long?) {
        prefs.edit {
            if (expiryAtMillis == null) remove(KEY_MUTE_EXPIRY_PREFIX + roomId) else putLong(KEY_MUTE_EXPIRY_PREFIX + roomId, expiryAtMillis)
        }
    }

    override fun allMuteExpiries(): Map<String, Long> =
        prefs.all.entries
            .filter { it.key.startsWith(KEY_MUTE_EXPIRY_PREFIX) && it.value is Long }
            .associate { it.key.removePrefix(KEY_MUTE_EXPIRY_PREFIX) to (it.value as Long) }

    override fun clear() = prefs.edit { clear() }

    private companion object {
        const val KEY_FORCE_CHANNEL_PREFIX = "force_channel_"
        const val KEY_MUTE_EXPIRY_PREFIX = "mute_expiry_"
        const val NO_EXPIRY = -1L
    }
}

/** `RoomLocalPrefs(context)`: the Android implementation behind the shared interface (same call as before). */
fun RoomLocalPrefs(context: Context): RoomLocalPrefs = SharedPreferencesRoomLocalPrefs(context)
