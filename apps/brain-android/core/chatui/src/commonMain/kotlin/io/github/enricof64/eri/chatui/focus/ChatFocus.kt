// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.focus

import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** Where the focus choice lives (the device's storage on iOS, memory in tests). */
interface FocusStore {
    fun get(): Boolean
    fun set(on: Boolean)
}

class MemoryFocusStore(private var on: Boolean = false) : FocusStore {
    override fun get() = on
    override fun set(on: Boolean) { this.on = on }
}

/** The same in the app's key-value storage (UserDefaults on iOS). */
class KeyValueFocusStore(private val storage: KeyValueStorage) : FocusStore {
    override fun get(): Boolean = storage.getString(KEY) == "1"
    override fun set(on: Boolean) { storage.putString(KEY, if (on) "1" else "0") }
    private companion object { const val KEY = "eri.chat.focus" }
}

/**
 * Focus mode of a conversation (SPEC §404.4): the header (title, agent, share, orb) and the composer's controls go away and
 * only the messages and the message field stay; the back arrow stays, with the way out of focus beside it. Android's focus
 * hides the list of a wide window (SPEC §78.5); a phone has no list beside the chat, so here the chrome is what goes.
 * The choice is the person's, kept on the device, and is the same for every chat.
 */
class ChatFocus(private val store: FocusStore) {
    private val _on = MutableStateFlow(store.get())
    val on: StateFlow<Boolean> = _on.asStateFlow()

    fun toggle() { set(!_on.value) }

    fun set(on: Boolean) {
        if (on == _on.value) return
        _on.value = on
        store.set(on)
    }
}
