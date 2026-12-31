// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.theme

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class ThemeModeStoreTest {
    private class Mem(var value: String? = null) : ThemeStorage {
        override fun get() = value
        override fun put(value: String) { this.value = value }
    }

    @Test fun defaultIsSystemAndNothingIsStoredYet() {
        val store = ThemeModeStore(Mem())
        assertEquals(ThemeMode.SYSTEM, store.read())
        assertFalse(store.isSet())
    }

    @Test fun theChoiceIsPersistedAndSharedByEveryReader() {
        val mem = Mem()
        ThemeModeStore(mem).write(ThemeMode.DARK)
        // a second store over the same slot (another app screen) sees the same choice
        assertEquals(ThemeMode.DARK, ThemeModeStore(mem).read())
        assertTrue(ThemeModeStore(mem).isSet())
        ThemeModeStore(mem).write(ThemeMode.LIGHT)
        assertEquals(ThemeMode.LIGHT, ThemeModeStore(mem).read())
    }

    @Test fun unknownValuesFallBackToSystem() {
        assertEquals(ThemeMode.SYSTEM, ThemeModeStore(Mem("SEPIA")).read())
        assertEquals(ThemeMode.SYSTEM, ThemeModeStore.parse(null))
    }
}
