package io.github.enricof64.eri.ui.theme

import android.content.Context
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * The theme chosen in Settings (system / light / dark), kept on the phone
 * (per app). Default: follow the system.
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

    fun set(context: Context, mode: ThemeMode) {
        context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY, mode.name).apply()
        _mode.value = mode
    }

    private fun read(context: Context): ThemeMode =
        parse(context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY, null))

    /** Unknown or missing → [ThemeMode.SYSTEM]. */
    fun parse(raw: String?): ThemeMode = ThemeMode.entries.firstOrNull { it.name == raw } ?: ThemeMode.SYSTEM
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
    BrainTheme(mode, content)
}
