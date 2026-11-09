package io.github.enricof64.eri.messaggi.ui

import android.media.MediaPlayer
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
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
 */
class AudioPlaybackController(private val scope: CoroutineScope) {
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
            mp.setDataSource(file.absolutePath)
            mp.setOnCompletionListener { reset() }
            mp.prepare()
            mp.start()
        } catch (e: Exception) {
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
        player?.let { runCatching { it.pause() } }
        isPlaying = false
    }

    private fun resumeCurrent() {
        player?.let { runCatching { it.start() } }
        isPlaying = true
    }

    fun seekTo(positionMs: Int) {
        player?.let { runCatching { it.seekTo(positionMs) } }
        positionMillis = positionMs
    }

    private fun reset() {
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
