// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.ui.theme.ThemeMode
import kotlin.test.Test
import kotlin.test.assertEquals

class ThemePrefsTest {
    private class Mem : KeyValueStorage {
        val m = mutableMapOf<String, String>()
        override fun getString(key: String) = m[key]
        override fun putString(key: String, value: String?) { if (value == null) m.remove(key) else m[key] = value }
    }

    @Test fun theChoiceIsRememberedAndAnythingUnknownMeansTheSystem() {
        val s = Mem()
        assertEquals(ThemeMode.SYSTEM, ThemePrefs.read(s))
        ThemePrefs.write(s, ThemeMode.DARK); assertEquals(ThemeMode.DARK, ThemePrefs.read(s))
        s.m["brain.theme"] = "SEPIA"; assertEquals(ThemeMode.SYSTEM, ThemePrefs.read(s))
        assertEquals(ThemeMode.SYSTEM, ThemePrefs.read(null))
    }
}
