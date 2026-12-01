// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import android.content.Context
import java.security.MessageDigest
import java.security.SecureRandom

/**
 * `MainActivity` is exported (launcher, brain:// links), so another app can send it `ACTION_NEW_CHAT` with `EXTRA_VOICE` and start
 * the microphone (audit 2026-11-29). The intents WE build (widgets, shortcuts) carry a per-install secret in `EXTRA_NONCE`; the
 * activity ignores a new-chat request without it. Other apps cannot read it: it lives in this app's private preferences.
 */
object NewChatGuard {
    private const val PREFS = "new_chat_guard"
    private const val KEY = "nonce"

    fun nonce(context: Context): String {
        val prefs = context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        prefs.getString(KEY, null)?.takeIf { it.length >= 32 }?.let { return it }
        val fresh = ByteArray(24).also { SecureRandom().nextBytes(it) }.joinToString("") { "%02x".format(it) }
        prefs.edit().putString(KEY, fresh).apply()
        return fresh
    }

    /** Constant-time comparison; a missing value never matches. */
    fun matches(expected: String, given: String?): Boolean =
        given != null && expected.isNotEmpty() && MessageDigest.isEqual(expected.toByteArray(), given.toByteArray())
}
