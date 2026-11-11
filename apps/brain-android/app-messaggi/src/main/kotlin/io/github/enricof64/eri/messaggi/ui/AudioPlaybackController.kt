package io.github.enricof64.eri.messaggi.ui

import android.content.Context
import android.media.AudioAttributes
import android.media.MediaPlayer
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.messaggi.data.ProximityEarpieceRouter
import java.io.File
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * One shared [MediaPlayer] for the whole open [ConversationScreen] (P1 point 2) — starting a
 * second voice note/audio bubble stops whatever was already playing, the same behaviour every
 * other chat app has. Without this, each [AudioBubble] holding its own player could end up
 * playing two messages on top of each other.
 *
 * Plays from a local [File] only (see [io.github.enricof64.eri.messaggi.data.MediaFileCache]'s
 * doc on why: this homeserver does not support HTTP `Range`, so seeking against the live
 * authenticated URL would not work correctly) — [seekTo] is therefore a plain, always-correct
 * local-file seek.
 *
 * WhatsApp-style earpiece routing (see [ProximityEarpieceRouter]): [context] is only used to
 * reach [android.hardware.SensorManager]/[android.media.AudioManager], so the caller passes
 * `applicationContext` — no Activity lifecycle is needed for either.
 */
class AudioPlaybackController(private val scope: CoroutineScope, context: Context) {
    var playingEventId by mutableStateOf<String?>(null)
        private set
    var isPlaying by mutableStateOf(false)
        private set
    var positionMillis by mutableStateOf(0)
        private set
    var durationMillis by mutableStateOf(0)
        private set

    private var player: MediaPlayer? = null
    private var tickerJob: Job? = null
    private val proximityRouter = ProximityEarpieceRouter(context)

    /** Play/pause for [eventId]'s bubble. Switching to a different message's bubble while one is
     * already playing stops that one first. */
    fun toggle(eventId: String, file: File) {
        if (playingEventId == eventId && player != null) {
            if (isPlaying) pauseCurrent() else resumeCurrent()
        } else {
            startNew(eventId, file)
        }
    }

    private fun startNew(eventId: String, file: File) {
        reset()
        val mp = MediaPlayer()
        try {
            // VOICE_COMMUNICATION/SPEECH, not the default MUSIC/media attributes: this is what
            // makes the earpiece route sound right (correct gain staging for an in-call-style
            // output) instead of just quieter media audio — and it must be set before prepare(),
            // same as setDataSource.
            mp.setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build(),
            )
            mp.setDataSource(file.absolutePath)
            mp.setOnCompletionListener { reset() }
            mp.prepare()
            proximityRouter.start(mp)
            mp.start()
        } catch (e: Exception) {
            proximityRouter.stop()
            runCatching { mp.release() }
            return
        }
        player = mp
        playingEventId = eventId
        isPlaying = true
        durationMillis = mp.duration
        positionMillis = 0
        tickerJob = scope.launch {
            while (true) {
                delay(200)
                val current = player ?: break
                positionMillis = runCatching { current.currentPosition }.getOrDefault(positionMillis)
            }
        }
    }

    private fun pauseCurrent() {
        proximityRouter.stop()
        player?.let { runCatching { it.pause() } }
        isPlaying = false
    }

    private fun resumeCurrent() {
        player?.let {
            proximityRouter.start(it)
            runCatching { it.start() }
        }
        isPlaying = true
    }

    fun seekTo(positionMs: Int) {
        player?.let { runCatching { it.seekTo(positionMs) } }
        positionMillis = positionMs
    }

    /** Stops playback if [eventId]'s bubble happens to be the one currently playing — a no-op
     * otherwise. [ConversationScreen]'s voice-note review step (feature request, Part B) calls
     * this before discarding or sending a staged recording, so [MediaPlayer] never keeps playing
     * audio out from under a file about to be deleted (Delete) or uploaded then deleted on
     * success (Send) — [eventId] there is a synthetic id, never a real `event_id`, since the
     * message does not exist on the wire yet. */
    fun stopIfPlaying(eventId: String) {
        if (playingEventId == eventId) reset()
    }

    private fun reset() {
        proximityRouter.stop()
        tickerJob?.cancel()
        tickerJob = null
        player?.let { runCatching { it.release() } }
        player = null
        playingEventId = null
        isPlaying = false
        positionMillis = 0
        durationMillis = 0
    }

    /** Called from `DisposableEffect`'s `onDispose` when [ConversationScreen] leaves composition
     * — never leaves a [MediaPlayer] (and the microphone/audio-focus state it can hold) alive
     * past the screen that created it. */
    fun release() = reset()
}
