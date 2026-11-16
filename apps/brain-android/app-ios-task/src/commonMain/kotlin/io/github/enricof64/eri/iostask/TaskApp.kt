package io.github.enricof64.eri.iostask

import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.tasks.ui.NoProfileScreen
import io.github.enricof64.eri.tasks.ui.TasksApp
import io.github.enricof64.eri.tasks.ui.TasksEnv
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

/** What the platform side gives the shared screens. */
class TaskAppEnv(
    val repository: BrainRepository,
    /** The tasks of one profile: its SQLite file and its sync (iOS side). Closed with [TasksSession.close]. */
    val openSession: suspend (profileId: String) -> TasksSession,
    /** DEBUG SEAM: runs before the UI (seeds a profile from the launch arguments); never in release builds. */
    val devPrepare: suspend () -> Unit = {},
)

/** One profile's open tasks: what [TasksEnv] needs plus the way to close it. */
class TasksSession(val env: TasksEnv, val close: () -> Unit, val prepare: suspend () -> Unit = {})

/** ERI Task on iOS: the shared screens (:core:tasks) on the active profile. */
@Composable
fun TaskApp(env: TaskAppEnv) {
    BrainTheme(ThemeMode.SYSTEM) {
        var ready by remember { mutableStateOf(false) }
        LaunchedEffect(Unit) { env.devPrepare(); ready = true }
        if (!ready) return@BrainTheme
        val profiles by env.repository.profiles.state.collectAsState()
        val active = profiles.active
        if (active == null) {
            NoProfileScreen()
            return@BrainTheme
        }
        var session by remember(active.id) { mutableStateOf<TasksSession?>(null) }
        LaunchedEffect(active.id) { val s = env.openSession(active.id); s.prepare(); session = s }
        DisposableEffect(active.id) { onDispose { session?.close?.invoke() } }
        val s = session ?: return@BrainTheme
        TasksApp(s.env)
    }
}
