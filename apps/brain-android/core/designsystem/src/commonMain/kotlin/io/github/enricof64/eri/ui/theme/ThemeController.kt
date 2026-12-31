// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.theme

import androidx.compose.runtime.staticCompositionLocalOf

/** Where the one theme choice is kept (a string slot): shared preferences on Android, a test double in tests. */
interface ThemeStorage {
    fun get(): String?
    fun put(value: String)
}

/**
 * The single theme setting of every app (System / Light / Dark). Missing or unknown values mean
 * [ThemeMode.SYSTEM], so a fresh install follows the phone.
 */
class ThemeModeStore(private val storage: ThemeStorage) {
    fun read(): ThemeMode = parse(storage.get())
    fun isSet(): Boolean = storage.get() != null
    fun write(mode: ThemeMode) = storage.put(mode.name)

    companion object {
        fun parse(raw: String?): ThemeMode = ThemeMode.entries.firstOrNull { it.name == raw } ?: ThemeMode.SYSTEM
    }
}

/** The current choice and how to change it, handed down by the host's theme wrapper. */
class ThemeController(val mode: ThemeMode, val onChange: (ThemeMode) -> Unit)

/** Null where the host has no theme setting (the shared row then draws nothing). */
val LocalThemeController = staticCompositionLocalOf<ThemeController?> { null }
