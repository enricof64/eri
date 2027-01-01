// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.theme

import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.unit.Dp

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

/**
 * [BrainTheme] with the person's choice kept in [storage] (iOS and desktop, where no host wrapper exists): it provides the
 * [ThemeController] the shared theme row needs. With a null [storage] it just follows the system and no picker appears.
 */
@Composable
fun BrainStoredTheme(storage: ThemeStorage?, maxContentWidth: Dp = Dp.Unspecified, content: @Composable () -> Unit) {
    if (storage == null) { BrainTheme(ThemeMode.SYSTEM, maxContentWidth, content); return }
    val store = remember(storage) { ThemeModeStore(storage) }
    var mode by remember(store) { mutableStateOf(store.read()) }
    val controller = remember(mode, store) { ThemeController(mode) { mode = it; store.write(it) } }
    CompositionLocalProvider(LocalThemeController provides controller) { BrainTheme(mode, maxContentWidth, content) }
}
