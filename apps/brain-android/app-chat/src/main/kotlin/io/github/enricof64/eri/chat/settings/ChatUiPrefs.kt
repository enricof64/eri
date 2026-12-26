// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.settings

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.appsettings.AppSettingsBinding
import io.github.enricof64.eri.shared.appsettings.AppSettingsFields as F
import io.github.enricof64.eri.shared.appsettings.AppSettingsValues
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * ERI Chat's own preferences that are the person's choice (SPEC brain-assist §182.5):
 * focus mode per orientation (SPEC §78.5) and «Riprendi l'ultima chat» of the agent
 * gallery (SPEC §17.6). The server has them (`/v1/app/settings`, edited on the web
 * first); these SharedPreferences are the copy valid offline. [revision] moves when the
 * server's values are written, so the screens read them again.
 */
object ChatUiPrefs {
    private const val FOCUS = "chat-focus"
    private const val GALLERY = "chat_agent_gallery"
    private const val KEY_RESUME = "resume_last_chat"
    const val KEY_FOCUS_PORTRAIT = "focus_portrait"
    const val KEY_FOCUS_LANDSCAPE = "focus_landscape"

    private val _revision = MutableStateFlow(0)
    val revision: StateFlow<Int> = _revision.asStateFlow()

    /** Set by ChatApplication (the settings sync): a change made here, by field. */
    @Volatile var onUserChange: ((String) -> Unit)? = null

    fun focusPrefs(c: Context) = c.applicationContext.getSharedPreferences(FOCUS, Context.MODE_PRIVATE)
    private fun gallery(c: Context) = c.applicationContext.getSharedPreferences(GALLERY, Context.MODE_PRIVATE)

    fun focusField(key: String): String? = when (key) {
        KEY_FOCUS_PORTRAIT -> F.CHAT_FOCUS_PORTRAIT
        KEY_FOCUS_LANDSCAPE -> F.CHAT_FOCUS_LANDSCAPE
        else -> null
    }

    fun setFocus(c: Context, key: String, on: Boolean) {
        focusPrefs(c).edit { putBoolean(key, on) }
        focusField(key)?.let { onUserChange?.invoke(it) }
    }

    private const val URGENT = "urgent_call"
    private const val KEY_URGENT = "enabled"

    /** «Let the assistant call me for urgent things» (docs/operate/urgent-call.md): off until the person turns it on; the server keeps the same choice. */
    fun urgentCallEnabled(c: Context): Boolean = c.applicationContext.getSharedPreferences(URGENT, Context.MODE_PRIVATE).getBoolean(KEY_URGENT, false)

    fun setUrgentCallEnabled(c: Context, on: Boolean) {
        c.applicationContext.getSharedPreferences(URGENT, Context.MODE_PRIVATE).edit { putBoolean(KEY_URGENT, on) }
        onUserChange?.invoke(F.URGENT_CALL_ENABLED)
    }

    fun galleryResume(c: Context): Boolean = gallery(c).getBoolean(KEY_RESUME, false)

    fun setGalleryResume(c: Context, on: Boolean) {
        gallery(c).edit { putBoolean(KEY_RESUME, on) }
        onUserChange?.invoke(F.CHAT_GALLERY_RESUME_LAST)
    }

    /** The mirror of these preferences with the server's fields. */
    class Binding(context: Context) : AppSettingsBinding {
        private val app = context.applicationContext

        override fun local(into: AppSettingsValues) = into.copy(
            chatFocusPortrait = focusPrefs(app).getBoolean(KEY_FOCUS_PORTRAIT, false),
            chatFocusLandscape = focusPrefs(app).getBoolean(KEY_FOCUS_LANDSCAPE, false),
            chatGalleryResumeLast = galleryResume(app),
            urgentCallEnabled = urgentCallEnabled(app),
        )

        override fun localSet() = buildSet {
            if (focusPrefs(app).contains(KEY_FOCUS_PORTRAIT)) add(F.CHAT_FOCUS_PORTRAIT)
            if (focusPrefs(app).contains(KEY_FOCUS_LANDSCAPE)) add(F.CHAT_FOCUS_LANDSCAPE)
            if (gallery(app).contains(KEY_RESUME)) add(F.CHAT_GALLERY_RESUME_LAST)
            if (app.getSharedPreferences(URGENT, Context.MODE_PRIVATE).contains(KEY_URGENT)) add(F.URGENT_CALL_ENABLED)
        }

        override fun apply(v: AppSettingsValues) {
            var changed = false
            fun put(prefs: android.content.SharedPreferences, key: String, value: Boolean?) {
                if (value == null || (prefs.contains(key) && prefs.getBoolean(key, false) == value)) return
                prefs.edit { putBoolean(key, value) }
                changed = true
            }
            put(focusPrefs(app), KEY_FOCUS_PORTRAIT, v.chatFocusPortrait)
            put(focusPrefs(app), KEY_FOCUS_LANDSCAPE, v.chatFocusLandscape)
            put(gallery(app), KEY_RESUME, v.chatGalleryResumeLast)
            put(app.getSharedPreferences(URGENT, Context.MODE_PRIVATE), KEY_URGENT, v.urgentCallEnabled)
            if (changed) _revision.value += 1
        }
    }
}
