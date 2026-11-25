package io.github.enricof64.eri.chat.ui

import android.content.Context
import android.content.res.Configuration
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.chat.settings.ChatUiPrefs

/**
 * Focus mode of a wide window (SPEC §78.5): the list on the left is hidden and
 * only the conversation stays. Remembered separately for portrait and
 * landscape (an open foldable is used both ways); the person's choice, on the
 * server since SPEC brain-assist §182.5 (edited on the web too).
 */
class ChatFocus(private val store: Store, private val orientation: Orientation) : ChatFocusSwitch {
    enum class Orientation { PORTRAIT, LANDSCAPE }

    /** Where the two switches live (device storage in the app, a map in tests). */
    interface Store {
        fun get(key: String): Boolean
        fun set(key: String, on: Boolean)
    }

    private var state by mutableStateOf(store.get(key(orientation)))

    override val on: Boolean get() = state

    override fun toggle() {
        state = !state
        store.set(key(orientation), state)
    }

    companion object {
        fun key(o: Orientation) = "focus_" + o.name.lowercase()

        fun orientationOf(cfgOrientation: Int): Orientation =
            if (cfgOrientation == Configuration.ORIENTATION_LANDSCAPE) Orientation.LANDSCAPE else Orientation.PORTRAIT
    }
}

/** The person's choice, mirrored with the server (SPEC brain-assist §182.5, [ChatUiPrefs]). */
private class PrefsFocusStore(private val context: Context) : ChatFocus.Store {
    override fun get(key: String) = ChatUiPrefs.focusPrefs(context).getBoolean(key, false)
    override fun set(key: String, on: Boolean) = ChatUiPrefs.setFocus(context, key, on)
}

/** The focus switch of the current orientation (a rotation reads the other one; so does a change from the web). */
@Composable
fun rememberChatFocus(): ChatFocus {
    val ctx = LocalContext.current.applicationContext
    val o = ChatFocus.orientationOf(LocalConfiguration.current.orientation)
    val rev by ChatUiPrefs.revision.collectAsState()
    return remember(o, rev) { ChatFocus(PrefsFocusStore(ctx), o) }
}
