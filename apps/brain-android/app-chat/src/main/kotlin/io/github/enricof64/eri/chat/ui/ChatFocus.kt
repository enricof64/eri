// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import android.content.Context
import android.content.res.Configuration
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.chat.settings.ChatUiPrefs
import io.github.enricof64.eri.chatui.focus.ChatFocus
import io.github.enricof64.eri.chatui.focus.FocusStore

/**
 * Focus mode of a wide window (SPEC §78.5): the list on the left is hidden and only the conversation stays. The switch
 * itself is the shared [ChatFocus]; Android only says where it lives: one key per orientation (an open foldable is used
 * both ways), the person's choice, on the server since SPEC brain-assist §182.5 (edited on the web too).
 */
object ChatFocusKeys {
    fun key(landscape: Boolean) = if (landscape) ChatUiPrefs.KEY_FOCUS_LANDSCAPE else ChatUiPrefs.KEY_FOCUS_PORTRAIT

    fun isLandscape(cfgOrientation: Int) = cfgOrientation == Configuration.ORIENTATION_LANDSCAPE
}

/** One orientation's switch in the prefs mirrored with the server ([ChatUiPrefs]). */
private class PrefsFocusStore(private val context: Context, private val key: String) : FocusStore {
    override fun get() = ChatUiPrefs.focusPrefs(context).getBoolean(key, false)
    override fun set(on: Boolean) = ChatUiPrefs.setFocus(context, key, on)
}

/** The focus switch of the current orientation (a rotation reads the other one; so does a change from the web). */
@Composable
fun rememberChatFocus(): ChatFocusSwitch {
    val ctx = LocalContext.current.applicationContext
    val landscape = ChatFocusKeys.isLandscape(LocalConfiguration.current.orientation)
    val rev by ChatUiPrefs.revision.collectAsState()
    val focus = remember(landscape, rev) { ChatFocus(PrefsFocusStore(ctx, ChatFocusKeys.key(landscape))) }
    val on by focus.on.collectAsState()
    return remember(focus, on) { object : ChatFocusSwitch { override val on = on; override fun toggle() = focus.toggle() } }
}
