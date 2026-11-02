package io.github.enricof64.eri.notes.ui

import android.Manifest
import android.content.Context
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.assist.voice.LazySileroVad
import io.github.enricof64.eri.assist.voice.MicCapture
import io.github.enricof64.eri.assist.voice.hasMicPermission
import io.github.enricof64.eri.notes.NotesContainer
import io.github.enricof64.eri.shared.assist.voice.DictationSession
import io.github.enricof64.eri.shared.assist.voice.DictationState
import io.github.enricof64.eri.shared.assist.voice.DictationUnavailableException
import io.github.enricof64.eri.shared.assist.voice.Pcm
import io.github.enricof64.eri.shared.assist.voice.ServerLiveDictation
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import java.util.Locale

/**
 * Ticket #44: dictation into a note's body with the server's speech-to-text,
 * built on the same streamed [DictationSession] as ERI Chat's composer (SPEC
 * §91): the text appears while it is spoken (`state.partial`, tentative), not
 * only at the end. A live socket (`/v1/app/transcribe/ws`, shared with Chat)
 * carries the partials; `/v1/notes/transcribe` (POST, the note-specific
 * endpoint already in use) is the fallback whenever the socket is unreachable
 * or breaks mid-dictation. Online only — notes have no on-device fallback
 * (never add a cloud service for this: both endpoints already exist).
 * One instance per editor screen.
 */
class NoteDictation(context: Context, private val app: NotesContainer, onText: (String) -> Unit) {
    private val appContext = context.applicationContext
    private val main = Handler(Looper.getMainLooper())

    @OptIn(ExperimentalCoroutinesApi::class)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default.limitedParallelism(1))

    private val lang = { Locale.getDefault().language.takeIf { it.length == 2 } }

    /** Written only on the main thread: the final text and the end of the partial land together. */
    private val ui = MutableStateFlow(DictationState())

    private val session = DictationSession(
        scope = scope,
        // VOICE_RECOGNITION: no echo canceller needed (nothing plays while dictating into a note).
        capture = MicCapture(appContext, MediaRecorder.AudioSource.VOICE_RECOGNITION),
        vad = LazySileroVad(appContext),
        transcribe = { pcm, sampleRate ->
            if (!app.reachability.online()) throw DictationUnavailableException()
            app.repository.notes().transcribe(Pcm.toWav(pcm, sampleRate), "audio/wav", lang())
        },
        onText = { t -> main.post { ui.value = ui.value.copy(partial = ""); onText(t) } },
        live = ServerLiveDictation.opener(scope) {
            if (!app.reachability.online()) null
            else try {
                app.repository.transcribe().openLive(lang())
            } catch (e: BrainApiException) {
                // an older server without the socket, or no network: falls back without partials
                null
            }
        },
    )

    init {
        scope.launch { session.state.collect { s -> main.post { ui.value = s } } }
    }

    val state: StateFlow<DictationState> = ui.asStateFlow()

    fun toggle() = session.toggle()
    fun clearError() = session.clearError()

    fun close() {
        session.cancel()
        scope.launch { scope.cancel() }
    }
}

/** Dictation for one editor: lives as long as it, ends when it leaves the screen. */
@Composable
fun rememberNoteDictation(app: NotesContainer, onText: (String) -> Unit): NoteDictation {
    val context = LocalContext.current
    val latest by rememberUpdatedState(onText)
    val d = remember { NoteDictation(context, app) { t -> latest(t) } }
    DisposableEffect(d) { onDispose { d.close() } }
    return d
}

/** Runs [action] once the microphone permission is there, asking for it first if needed. */
@Composable
fun rememberWithMic(onDenied: () -> Unit): (() -> Unit) -> Unit {
    val context = LocalContext.current
    var pending by remember { mutableStateOf<(() -> Unit)?>(null) }
    val denied by rememberUpdatedState(onDenied)
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        val p = pending
        pending = null
        if (granted && p != null) p() else denied()
    }
    return { action ->
        if (context.hasMicPermission()) action() else {
            pending = action
            ask.launch(Manifest.permission.RECORD_AUDIO)
        }
    }
}
