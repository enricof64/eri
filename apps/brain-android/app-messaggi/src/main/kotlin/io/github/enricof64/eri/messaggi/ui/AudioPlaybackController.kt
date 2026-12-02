// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaPlayer
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import androidx.core.content.ContextCompat
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.messaggi.data.FocusAction
import io.github.enricof64.eri.messaggi.data.PlaybackTimeline
import io.github.enricof64.eri.messaggi.data.remainingStartDelay
import io.github.enricof64.eri.messaggi.data.ProximityEarpieceRouter
import io.github.enricof64.eri.messaggi.data.focusAction
import io.github.enricof64.eri.messaggi.data.playbackUsage
import io.github.enricof64.eri.messaggi.voice.VoicePlaybackBridge
import io.github.enricof64.eri.messaggi.voice.VoicePlaybackService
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
    private val appContext: Context = context.applicationContext ?: context
    private val audioManager: AudioManager? = appContext.getSystemService(AudioManager::class.java)
    private var focusRequest: AudioFocusRequest? = null
    /** Paused by an audio-focus loss (not by the person): resumes when focus comes back. */
    private var pausedByFocus = false
    private var noisyReceiver: BroadcastReceiver? = null
    private var currentTitle: String? = null

    var playingEventId by mutableStateOf<String?>(null)
        private set
    var isPlaying by mutableStateOf(false)
        private set
    var positionMillis by mutableStateOf(0)
        private set
    var durationMillis by mutableStateOf(0)
        private set

    /** WhatsApp-style playback rate (feature request): one "current speed" for the whole
     * screen session, not per-message/per-chat — matches WhatsApp's own actual behaviour, a
     * single rate that carries across whichever voice note plays next within this conversation.
     * This controller is owned by [ConversationViewModel] (see its own doc on why — a rotation
     * must not reset it), so in practice that means "for as long as this chat stays open",
     * resetting when the chat is actually left (back navigation) and a fresh controller is built
     * for the next one opened — simplest reading of "app-wide for the session" that needs no new
     * singleton/global state. Per-message memory would be unasked-for complexity for a
     * difference nobody notices. Never touched by [reset] for that reason — switching bubbles
     * within the same chat must not reset it. */
    var playbackSpeed by mutableStateOf(1.0f)
        private set

    private var player: MediaPlayer? = null
    private var tickerJob: Job? = null
    /** The pending start of the sound (see [PLAY_START_DELAY_MS]); null once it started or was cancelled. */
    private var startJob: Job? = null
    /** The player is really playing (not just waiting out the start delay): `setPlaybackParams` on a
     * prepared player acts as `start()`, so the speed must never be applied before this is true. */
    private var started = false
    /** `onPrepared` has run for the current player (seek/position/start are only legal after it). */
    private var prepared = false
    private var timeline = PlaybackTimeline(0L)
    private val proximityRouter = ProximityEarpieceRouter(context, onFarAfterNear = ::pauseFromProximity)

    /** WhatsApp: ear → away pauses the note (router already armed only after a real NEAR). */
    private fun pauseFromProximity() {
        if (isPlaying) pauseCurrent()
    }

    /** The conversation left the foreground (`ON_STOP`: screen off, home, another app): playback CONTINUES —
     * the foreground [VoicePlaybackService] keeps the process alive and the `MediaPlayer` holds a partial
     * wake lock. It used to pause here, which is exactly why a note stopped when the screen timed out or the
     * power button was pressed (SPEC 817). Kept as a named no-op so the lifecycle hook stays explicit. */
    fun onHostStopped() = Unit

    /** Play/pause for [eventId]'s bubble. Switching to a different message's bubble while one is
     * already playing stops that one first. */
    fun toggle(eventId: String, file: File, title: String? = null) {
        if (playingEventId == eventId && player != null) {
            if (isPlaying) pauseCurrent() else resumeCurrent()
        } else {
            startNew(eventId, file, title)
        }
    }

    private fun startNew(eventId: String, file: File, title: String?) {
        reset()
        currentTitle = title
        timeline = PlaybackTimeline(SystemClock.elapsedRealtime())
        val mp = MediaPlayer()
        try {
            // Partial wake lock held by the MediaPlayer itself ONLY while it is playing: the CPU keeps
            // decoding with the screen off. Needs WAKE_LOCK (already declared); must precede prepare().
            mp.setWakeMode(appContext, PowerManager.PARTIAL_WAKE_LOCK)
            // VOICE_COMMUNICATION/SPEECH, not the default MUSIC/media attributes: this is what
            // makes the earpiece route sound right (correct gain staging for an in-call-style
            // output) instead of just quieter media audio — and it must be set before prepare(),
            // same as setDataSource.
            // With headphones/earbuds connected the note is plain media (it goes where the person already
            // listens); otherwise a communication stream, so the earpiece route sounds right.
            val external = proximityRouter.externalRouteActive()
            mp.setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(playbackUsage(external))
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build(),
            )
            mp.setDataSource(file.absolutePath)
            mp.setOnCompletionListener { reset() }
            mp.setOnErrorListener { _, _, _ -> if (player === mp) reset(); true }
            // prepareAsync, not prepare(): the container parse + decoder setup used to block the main
            // thread between the tap and the first frame. The result arrives on the main looper.
            mp.setOnPreparedListener { onPrepared(mp, external) }
            player = mp
            prepared = false
            playingEventId = eventId
            isPlaying = true          // the bubble shows «playing» at once, like before
            positionMillis = 0
            publish(playing = true, position = 0, duration = durationMillis)
            startService()
            mp.prepareAsync()
        } catch (e: Exception) {
            reset()
            return
        }
        tickerJob = scope.launch {
            while (true) {
                delay(200)
                val current = player ?: break
                if (prepared) positionMillis = runCatching { current.currentPosition }.getOrDefault(positionMillis)
            }
        }
    }

    private fun onPrepared(mp: MediaPlayer, external: Boolean) {
        if (player !== mp) return
        prepared = true
        durationMillis = runCatching { mp.duration }.getOrDefault(0)
        timeline.mark(PlaybackTimeline.Stage.PREPARED, SystemClock.elapsedRealtime())
        requestFocus(external)
        registerNoisy()
        publish(playing = isPlaying)
        // Paused (or closed) while it was still preparing: stay ready, the next resume starts it.
        if (!isPlaying) return
        proximityRouter.start(mp)
        // AFTER proximityRouter.start(mp), not right after prepare: MediaPlayer's own docs say that on a
        // prepared player, setPlaybackParams with a non-zero speed (ANY non-zero speed, including 1.0) is
        // equivalent to calling start() — so applying it any earlier would start audio before the router has
        // forced MODE_IN_COMMUNICATION/the speaker route, sending the first instant of every note to the
        // earpiece. applySpeed swallows any OEM rejection on its own, so a new note always starts at whatever
        // playbackSpeed was last selected, silently falling back to 1x if that's refused.
        // The sound starts PLAY_START_DELAY_MS after the TAP (not after the preparation, as before): the
        // preparation and the route set-up now overlap that wait instead of adding to it. Not with
        // headphones: nothing to bring to the ear.
        val remaining = remainingStartDelay(if (external) 0L else PLAY_START_DELAY_MS, SystemClock.elapsedRealtime() - timeline.tapAt)
        startJob?.cancel()
        startJob = scope.launch {
            if (remaining > 0) delay(remaining)
            if (player === mp) {
                applySpeed(mp, playbackSpeed)
                runCatching { mp.start() }
                started = true
                timeline.mark(PlaybackTimeline.Stage.STARTED, SystemClock.elapsedRealtime())
                Log.i("VoiceLatency", timeline.summary(PLAY_START_DELAY_MS))
            }
        }
    }

    private fun pauseCurrent(byFocus: Boolean = false) {
        startJob?.cancel()
        startJob = null
        started = false
        proximityRouter.stop()
        player?.let { runCatching { it.pause() } }
        isPlaying = false
        pausedByFocus = byFocus
        if (!byFocus) abandonFocus()
        unregisterNoisy()
        publish(playing = false)
    }

    private fun resumeCurrent() {
        player?.let {
            pausedByFocus = false
            if (!prepared) {
                // Still preparing (paused during the first moments): onPrepared starts it.
                isPlaying = true
                publish(playing = true)
                startService()
                return
            }
            requestFocus(proximityRouter.externalRouteActive())
            registerNoisy()
            publish(playing = true)
            startService()
            proximityRouter.start(it)
            // Same half-second as a new note: the phone may have been put down while paused.
            val delayMs = if (proximityRouter.externalRouteActive()) 0L else PLAY_START_DELAY_MS
            startJob?.cancel()
            startJob = scope.launch {
                if (delayMs > 0) delay(delayMs)
                if (player === it) {
                    runCatching { it.start() }
                    // Picks up a speed selected via cycleSpeed() WHILE paused (that call deliberately
                    // leaves the live player alone — see its own doc) — applied after it.start(), when
                    // the player is already Started, so this is a plain rate change here, not another
                    // implicit start().
                    applySpeed(it, playbackSpeed)
                    started = true
                }
            }
        }
        isPlaying = true
    }

    fun seekTo(positionMs: Int) = seekToPosition(positionMs)

    private fun seekToPosition(positionMs: Int) {
        player?.let { runCatching { it.seekTo(positionMs) } }
        positionMillis = positionMs
        publish(playing = isPlaying, position = positionMs)
    }

    /** Tap target on the currently-loaded bubble (see [AudioBubble]'s speed label) — advances
     * [playbackSpeed] and, ONLY while actually [isPlaying], re-applies the new rate to the SAME
     * [MediaPlayer] immediately. Deliberately skipped while paused: on a prepared/paused player,
     * `setPlaybackParams` with any non-zero speed is documented to act as `start()` (see
     * [startNew]'s own doc on the same quirk), so applying it here would silently resume a
     * bubble the user had paused. A speed picked while paused still takes effect — the next
     * [resumeCurrent] applies it when actually starting the player back up. */
    fun cycleSpeed() {
        playbackSpeed = nextPlaybackSpeed(playbackSpeed)
        if (isPlaying && started) player?.let { applySpeed(it, playbackSpeed) }
    }

    /** Best-effort only: a `playbackParams` rejection on some OEM — the exact kind of thing every
     * other player call in this file already guards with `runCatching` — must never crash
     * playback outright. Silently leaves the player at whatever rate it already had instead of
     * propagating. */
    private fun applySpeed(mp: MediaPlayer, speed: Float) {
        runCatching { mp.playbackParams = mp.playbackParams.setSpeed(speed) }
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
        prepared = false
        teardownSession()
        startJob?.cancel()
        startJob = null
        started = false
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

    // --- foreground service, MediaSession bridge, audio focus, becoming-noisy (SPEC 817) ---

    private val commands = object : VoicePlaybackBridge.Commands {
        // Called from the MediaSession/notification on the main thread.
        override fun play() { if (player != null && !isPlaying) resumeCurrent() }
        override fun pause() { if (isPlaying) pauseCurrent() }
        override fun seekTo(positionMs: Int) = seekToPosition(positionMs)
        override fun stop() = reset()
    }

    private fun publish(playing: Boolean, position: Int = positionMillis, duration: Int = durationMillis) {
        VoicePlaybackBridge.commands = commands
        VoicePlaybackBridge.publish(VoicePlaybackBridge.Snapshot(currentTitle, playing, position, duration, playbackSpeed))
    }

    private fun startService() {
        runCatching { ContextCompat.startForegroundService(appContext, Intent(appContext, VoicePlaybackService::class.java)) }
    }

    private fun teardownSession() {
        abandonFocus()
        unregisterNoisy()
        pausedByFocus = false
        if (VoicePlaybackBridge.commands === commands) {
            VoicePlaybackBridge.commands = null
            VoicePlaybackBridge.publish(null)
        }
    }

    private val focusListener = AudioManager.OnAudioFocusChangeListener { change ->
        when (focusAction(change, isPlaying, pausedByFocus)) {
            FocusAction.PAUSE_FOR_GOOD -> if (isPlaying) pauseCurrent(byFocus = false) else { pausedByFocus = false; abandonFocus() }
            FocusAction.PAUSE_TRANSIENT -> pauseCurrent(byFocus = true)
            FocusAction.RESUME -> resumeCurrent()
            FocusAction.NONE -> Unit
        }
    }

    private fun requestFocus(external: Boolean) {
        val am = audioManager ?: return
        abandonFocus()
        val req = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(playbackUsage(external))
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build(),
            )
            .setOnAudioFocusChangeListener(focusListener)
            .build()
        // Played even when not granted (e.g. during a call): a voice note the person explicitly tapped is
        // never refused, focus only decides who gets paused later.
        runCatching { am.requestAudioFocus(req) }
        focusRequest = req
    }

    private fun abandonFocus() {
        focusRequest?.let { r -> runCatching { audioManager?.abandonAudioFocusRequest(r) } }
        focusRequest = null
    }

    /** Headphones unplugged / Bluetooth dropped: pause instead of blasting the note out of the speaker. */
    private fun registerNoisy() {
        if (noisyReceiver != null) return
        val r = object : BroadcastReceiver() {
            override fun onReceive(context: Context?, intent: Intent?) {
                if (isPlaying) pauseCurrent()
            }
        }
        ContextCompat.registerReceiver(appContext, r, IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY), ContextCompat.RECEIVER_NOT_EXPORTED)
        noisyReceiver = r
    }

    private fun unregisterNoisy() {
        noisyReceiver?.let { runCatching { appContext.unregisterReceiver(it) } }
        noisyReceiver = null
    }
}

/** Half a second between the tap on «play» and the first sound (feature request: time to bring the
 * phone to the ear before the voice note starts). Not applied when headphones are connected. */
const val PLAY_START_DELAY_MS = 500L

/** 1x → 1.5x → 2x → 1x (feature request: WhatsApp-style playback-speed cycling). Pure/testable on
 * its own, no [MediaPlayer] involved — same "pure core + thin Android wrapper" split
 * [io.github.enricof64.eri.messaggi.data.ProximityEarpieceRouter]'s `routeFor`/`isNearProximity`
 * already use. Falls back to 1x on any value outside the three it ever produces itself, so a
 * stray float can never get the cycle stuck on an unlabeled rate. */
internal fun nextPlaybackSpeed(current: Float): Float = when (current) {
    1.0f -> 1.5f
    1.5f -> 2.0f
    else -> 1.0f
}

/** Display label for [nextPlaybackSpeed]'s three values — plain digits, matching the bubble's
 * existing mono duration [androidx.compose.material3.Text] rather than a new visual convention. */
internal fun speedLabel(speed: Float): String = when (speed) {
    1.5f -> "1.5×"
    2.0f -> "2×"
    else -> "1×"
}
