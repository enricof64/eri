// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.theme

import android.content.Context
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * The theme chosen in Settings (system / light / dark). Default: follow the system.
 * The person's choice lives on the server since SPEC §182.5 (`theme` of
 * `/v1/app/settings`, the same for every app): this is the phone's copy, valid offline.
 * A change made here calls [onUserChange] (the app pushes it); the server's value comes
 * in through [applyServer], which does not.
 */
object ThemeSettings {
    private const val PREFS = "brain_ui"
    private const val KEY = "theme_mode"

    private val _mode = MutableStateFlow<ThemeMode?>(null)

    /** The current choice (loaded on the first read). */
    fun mode(context: Context): StateFlow<ThemeMode?> {
        if (_mode.value == null) _mode.value = read(context)
        return _mode.asStateFlow()
    }

    /** Set by the app (its settings sync): called after a change made by the person here. */
    @Volatile var onUserChange: (() -> Unit)? = null

    fun set(context: Context, mode: ThemeMode) {
        write(context, mode)
        onUserChange?.invoke()
    }

    /** This phone has a theme of its own (the first sync pushes it). */
    fun isSet(context: Context): Boolean =
        context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE).contains(KEY)

    /** The server's theme (`system` | `light` | `dark`); unknown values ignored, nothing pushed back. */
    fun applyServer(context: Context, wire: String) {
        val mode = ThemeMode.entries.firstOrNull { it.name.equals(wire, ignoreCase = true) } ?: return
        if (mode != mode(context).value || !isSet(context)) write(context, mode)
    }

    /** The wire value of the current choice. */
    fun wire(context: Context): String = (mode(context).value ?: ThemeMode.SYSTEM).name.lowercase()

    private fun store(context: Context) = ThemeModeStore(object : ThemeStorage {
        private val prefs = context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        override fun get() = prefs.getString(KEY, null)
        override fun put(value: String) { prefs.edit().putString(KEY, value).apply() }
    })

    private fun write(context: Context, mode: ThemeMode) {
        store(context).write(mode)
        _mode.value = mode
    }

    private fun read(context: Context): ThemeMode = store(context).read()

    /** Unknown or missing → [ThemeMode.SYSTEM]. */
    fun parse(raw: String?): ThemeMode = ThemeModeStore.parse(raw)
}

/**
 * The theme of an app screen: the user's choice ([ThemeSettings], default:
 * follow the system) applied to [BrainTheme]; with [systemBars] the status and
 * navigation bar icons follow it (light icons on dark, dark on light).
 * Every app (Second Brain, Chat, Notes, Tasks) wraps its activities in this.
 */
@Composable
fun BrainAppTheme(systemBars: Boolean = true, content: @Composable () -> Unit) {
    val context = LocalContext.current
    val chosen by ThemeSettings.mode(context).collectAsStateWithLifecycle()
    val mode = chosen ?: ThemeMode.SYSTEM
    val dark = mode.isDark()
    if (systemBars) {
        val activity = context as? ComponentActivity
        LaunchedEffect(dark, activity) {
            if (activity == null) return@LaunchedEffect
            val t = android.graphics.Color.TRANSPARENT
            val bar = if (dark) SystemBarStyle.dark(t) else SystemBarStyle.light(t, t)
            activity.enableEdgeToEdge(statusBarStyle = bar, navigationBarStyle = bar)
        }
    }
    val controller = remember(mode) { ThemeController(mode) { ThemeSettings.set(context, it) } }
    CompositionLocalProvider(LocalThemeController provides controller) { BrainTheme(mode, content = content) }
}
