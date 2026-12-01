// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.ui.ChatFocusKeys
import io.github.enricof64.eri.chatui.focus.ChatFocus
import io.github.enricof64.eri.chatui.focus.FocusStore
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** SPEC §78.5: focus mode remembered per orientation; off by default. The switch is the shared one, the keys are Android's. */
class ChatFocusTest {
    private class MapStore(private val m: MutableMap<String, Boolean>, private val key: String) : FocusStore {
        override fun get() = m[key] ?: false
        override fun set(on: Boolean) { m[key] = on }
    }

    private fun focus(m: MutableMap<String, Boolean>, landscape: Boolean) = ChatFocus(MapStore(m, ChatFocusKeys.key(landscape)))

    @Test fun perOrientation() {
        val m = mutableMapOf<String, Boolean>()
        val portrait = focus(m, landscape = false)
        assertFalse(portrait.on.value)
        portrait.toggle()
        assertTrue(portrait.on.value)
        // the landscape switch is its own
        assertFalse(focus(m, landscape = true).on.value)
        // back to portrait: still focused
        assertTrue(focus(m, landscape = false).on.value)
        portrait.toggle()
        assertFalse(focus(m, landscape = false).on.value)
    }

    @Test fun keysAreTheOnesTheServerMirrors() {
        assertEquals("focus_portrait", ChatFocusKeys.key(false))
        assertEquals("focus_landscape", ChatFocusKeys.key(true))
        assertTrue(ChatFocusKeys.isLandscape(android.content.res.Configuration.ORIENTATION_LANDSCAPE))
        assertFalse(ChatFocusKeys.isLandscape(android.content.res.Configuration.ORIENTATION_PORTRAIT))
    }
}
