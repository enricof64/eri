// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.runtime.compositionLocalOf
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** Where the choice lives: the host's private preferences on this device only (never synced, never in a backup). */
interface AmountsStore {
    var hidden: Boolean
}

/** In memory; the default of the tests and of hosts without preferences. */
class MemoryAmountsStore(override var hidden: Boolean = false) : AmountsStore

/**
 * «Hide amounts»: the eye in the top bar. While on, every figure written through [FinanceFormat] is masked ([FinanceFormat.MASK]) on
 * every screen, including what a screen reader would read. It is a local setting of this app on this device; it never touches the app lock.
 */
class AmountsVisibility(private val store: AmountsStore = MemoryAmountsStore()) {
    private val state = MutableStateFlow(store.hidden)
    val hidden: StateFlow<Boolean> = state.asStateFlow()

    fun setHidden(value: Boolean) {
        store.hidden = value
        state.value = value
    }

    fun toggle() = setHidden(!state.value)
}

/** True while the person hides amounts: [rememberNumberStyle] reads it, so every screen below the shell follows without being told. */
internal val LocalAmountsHidden = compositionLocalOf { false }
