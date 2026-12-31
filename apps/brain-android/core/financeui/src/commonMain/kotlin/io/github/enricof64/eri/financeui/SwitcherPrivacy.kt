// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** Where the choice lives: the host's private preferences on this device only (never synced, never in a backup). */
interface SwitcherSettings {
    var enabled: Boolean
}

/** In memory; the default of the tests. */
class MemorySwitcherSettings(override var enabled: Boolean = SwitcherPrivacy.DEFAULT_ENABLED) : SwitcherSettings

/**
 * «Blank the app switcher while amounts are hidden»: a local option of this app on this device. It does nothing by itself: the host blanks the
 * preview of the app in the recent-apps list only when this option is on AND the person is hiding amounts ([shouldBlank]). Off by default, so
 * nothing changes for anyone who does not turn it on; and it never blocks screenshots (that is «Allow screenshots», a separate choice).
 */
class SwitcherPrivacy(private val store: SwitcherSettings = MemorySwitcherSettings()) {
    private val state = MutableStateFlow(store.enabled)
    val enabled: StateFlow<Boolean> = state.asStateFlow()

    fun setEnabled(value: Boolean) {
        store.enabled = value
        state.value = value
    }

    companion object {
        const val DEFAULT_ENABLED = false

        /** True only when both the option and «hide amounts» are on. */
        fun shouldBlank(optionEnabled: Boolean, amountsHidden: Boolean): Boolean = optionEnabled && amountsHidden
    }
}
