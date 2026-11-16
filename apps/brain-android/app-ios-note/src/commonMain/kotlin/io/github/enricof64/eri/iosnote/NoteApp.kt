package io.github.enricof64.eri.iosnote

import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.notes.ui.NoProfileScreen
import io.github.enricof64.eri.notes.ui.NotesApp
import io.github.enricof64.eri.notes.ui.NotesEnv
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

/** What the platform side gives the shared screens. */
class NoteAppEnv(
    val repository: BrainRepository,
    /** The notes of one profile: its SQLite file and its sync (iOS side). Closed with [NotesSession.close]. */
    val openSession: suspend (profileId: String) -> NotesSession,
    /** DEBUG SEAM: runs before the UI (seeds a profile from the launch arguments); never in release builds. */
    val devPrepare: suspend () -> Unit = {},
    val devOpen: String? = null,
    val devSearch: String? = null,
    val devNewText: String? = null,
)

/** One profile's open notes: what [NotesEnv] needs plus the way to close it. */
class NotesSession(val env: NotesEnv, val close: () -> Unit)

/** ERI Note on iOS: the shared screens (:core:notes) on the active profile. */
@Composable
fun NoteApp(env: NoteAppEnv) {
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
        var session by remember(active.id) { mutableStateOf<NotesSession?>(null) }
        LaunchedEffect(active.id) { session = env.openSession(active.id) }
        DisposableEffect(active.id) { onDispose { session?.close?.invoke() } }
        val s = session ?: return@BrainTheme
        val notes = remember(s) { with(s.env) { NotesEnv(store, sync, scope, clock, newId, env.devOpen, env.devSearch, env.devNewText) } }
        NotesApp(notes)
    }
}
