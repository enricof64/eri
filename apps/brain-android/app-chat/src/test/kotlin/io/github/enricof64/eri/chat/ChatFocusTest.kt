package io.github.enricof64.eri.chat

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** SPEC §78.5: focus mode remembered per orientation; off by default. */
class ChatFocusTest {
    private class MapStore : io.github.enricof64.eri.chat.ui.ChatFocus.Store {
        val m = mutableMapOf<String, Boolean>()
        override fun get(key: String) = m[key] ?: false
        override fun set(key: String, on: Boolean) { m[key] = on }
    }

    @Test fun perOrientation() {
        val store = MapStore()
        val portrait = io.github.enricof64.eri.chat.ui.ChatFocus(store, io.github.enricof64.eri.chat.ui.ChatFocus.Orientation.PORTRAIT)
        assertFalse(portrait.on)
        portrait.toggle()
        assertTrue(portrait.on)
        // the landscape switch is its own
        val landscape = io.github.enricof64.eri.chat.ui.ChatFocus(store, io.github.enricof64.eri.chat.ui.ChatFocus.Orientation.LANDSCAPE)
        assertFalse(landscape.on)
        // back to portrait: still focused
        assertTrue(io.github.enricof64.eri.chat.ui.ChatFocus(store, io.github.enricof64.eri.chat.ui.ChatFocus.Orientation.PORTRAIT).on)
        portrait.toggle()
        assertFalse(io.github.enricof64.eri.chat.ui.ChatFocus(store, io.github.enricof64.eri.chat.ui.ChatFocus.Orientation.PORTRAIT).on)
        assertEquals(io.github.enricof64.eri.chat.ui.ChatFocus.Orientation.LANDSCAPE,
            io.github.enricof64.eri.chat.ui.ChatFocus.orientationOf(android.content.res.Configuration.ORIENTATION_LANDSCAPE))
    }
}
