// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.content.Context
import androidx.core.content.edit

/** Remembers the last "Con:" chip the owner picked in the composer (Obj 1), so reopening "Nuovo
 * messaggio" does not reset to whatever sorts first. Device-local only, same reasoning as
 * `app-phone`'s `SimStore` (a channel id means nothing on another device/account). Also doubles
 * as the "default channel" for Obj 3's one-shot auto `start-chat` when `compose_number` matches
 * no existing room — see `MessaggiViewModel`.
 *
 * [channelIdFor]/[setChannelIdFor] are a restyle stage 3 addition: the design brief for the Chat
 * screen's own "INVIA CON" row asked for a PER-CHAT remembered choice, which this class did not
 * have before this round — [lastChannelId] above is a single GLOBAL value, used only by "Nuovo
 * messaggio"/Obj 3's one-shot default and left untouched here. Same `SharedPreferences` file,
 * one row per room id, rather than a new store: it is the same kind of fact ("which channel did
 * the owner pick, device-local"), just scoped more narrowly. */
class ComposerPrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("messaggi_composer", Context.MODE_PRIVATE)

    var lastChannelId: String?
        get() = prefs.getString(KEY_LAST_CHANNEL, null)
        set(value) { prefs.edit { putString(KEY_LAST_CHANNEL, value) } }

    /** `null` when the owner has never picked a non-default send channel in this room — the caller
     * then falls back to the room's own channel, never a guess. */
    fun channelIdFor(roomId: String): String? = prefs.getString(KEY_ROOM_CHANNEL_PREFIX + roomId, null)

    fun setChannelIdFor(roomId: String, channelId: String) {
        prefs.edit { putString(KEY_ROOM_CHANNEL_PREFIX + roomId, channelId) }
    }

    private companion object {
        const val KEY_LAST_CHANNEL = "last_channel_id"
        const val KEY_ROOM_CHANNEL_PREFIX = "room_channel_"
    }
}
