package io.github.enricof64.eri.messaggi.data

import android.content.Context
import androidx.core.content.edit

/** Remembers the last "Con:" chip Enrico picked in the composer (Obj 1), so reopening "Nuovo
 * messaggio" does not reset to whatever sorts first. Device-local only, same reasoning as
 * `app-phone`'s `SimStore` (a channel id means nothing on another device/account). Also doubles
 * as the "default channel" for Obj 3's one-shot auto `start-chat` when `compose_number` matches
 * no existing room — see `MessaggiViewModel`. */
class ComposerPrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("messaggi_composer", Context.MODE_PRIVATE)

    var lastChannelId: String?
        get() = prefs.getString(KEY_LAST_CHANNEL, null)
        set(value) { prefs.edit { putString(KEY_LAST_CHANNEL, value) } }

    private companion object {
        const val KEY_LAST_CHANNEL = "last_channel_id"
    }
}
