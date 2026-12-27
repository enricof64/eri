// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.privacy

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** Where the choice lives: the host's private preferences on this device only (never synced, never in a backup). */
interface ScreenshotSettings {
    var allowed: Boolean
}

/** In memory; the default of the tests. */
class MemoryScreenshotSettings(override var allowed: Boolean = ScreenshotPolicy.DEFAULT_ALLOWED) : ScreenshotSettings

/**
 * «Allow screenshots»: whether the host marks its window FLAG_SECURE. It is a local setting of ONE app on ONE device, shared by the
 * settings row (which calls [setAllowed]) and the activity (which collects [allowed] and applies it to the window at once, and again on
 * every re-creation because it reads the stored value). It never touches the app lock.
 */
class ScreenshotPolicy(private val store: ScreenshotSettings) {
    private val state = MutableStateFlow(store.allowed)
    val allowed: StateFlow<Boolean> = state.asStateFlow()

    fun setAllowed(value: Boolean) {
        store.allowed = value
        state.value = value
    }

    companion object {
        /** The owner's decision for now: allowed, so UI bugs can be reported with a screenshot. */
        const val DEFAULT_ALLOWED = true
    }
}
