package io.github.enricof64.eri.chat.ui

import android.content.Context
import android.content.res.Configuration
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext

/**
 * Focus mode of a wide window (SPEC §78.5): the list on the left is hidden and
 * only the conversation stays. Remembered separately for portrait and
 * landscape (an open foldable is used both ways), on this device.
 */
class ChatFocus(private val store: Store, private val orientation: Orientation) {
    enum class Orientation { PORTRAIT, LANDSCAPE }

    /** Where the two switches live (device storage in the app, a map in tests). */
    interface Store {
        fun get(key: String): Boolean
        fun set(key: String, on: Boolean)
    }

    private var state by mutableStateOf(store.get(key(orientation)))

    val on: Boolean get() = state

    fun toggle() {
        state = !state
        store.set(key(orientation), state)
    }

    companion object {
        fun key(o: Orientation) = "focus_" + o.name.lowercase()

        fun orientationOf(cfgOrientation: Int): Orientation =
            if (cfgOrientation == Configuration.ORIENTATION_LANDSCAPE) Orientation.LANDSCAPE else Orientation.PORTRAIT
    }
}

private class PrefsFocusStore(context: Context) : ChatFocus.Store {
    private val prefs = context.getSharedPreferences("chat-focus", Context.MODE_PRIVATE)
    override fun get(key: String) = prefs.getBoolean(key, false)
    override fun set(key: String, on: Boolean) { prefs.edit().putBoolean(key, on).apply() }
}

/** The focus switch of the current orientation (a rotation reads the other one). */
@Composable
fun rememberChatFocus(): ChatFocus {
    val ctx = LocalContext.current.applicationContext
    val o = ChatFocus.orientationOf(LocalConfiguration.current.orientation)
    return remember(o) { ChatFocus(PrefsFocusStore(ctx), o) }
}
