// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.PowerManager
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.messaggi.ui.StagedVoiceNote
import io.github.enricof64.eri.messaggi.voice.VoiceRecordingService
import java.io.File
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * The Android half of voice capture, owned by [io.github.enricof64.eri.messaggi.MessaggiContainer]
 * (process-level, so a rotation / activity recreation / leaving the chat never touches the
 * recording). It wraps [VoiceCaptureSession] and, only while a recording is open (see [session]'s
 * state), holds everything that keeps it alive and listens for everything that interrupts it:
 *  - a foreground service of type `microphone` ([VoiceRecordingService]) so that background /
 *    screen off does not stop the microphone (Android 11+ cuts a background app's mic otherwise);
 *  - a partial wake lock, so the CPU keeps encoding with the screen off;
 *  - audio focus: losing it (call, another app) interrupts, keeping the audio as a draft;
 *  - `ACTION_AUDIO_BECOMING_NOISY` (headset unplugged / Bluetooth dropped) interrupts too;
 *  - the recorder's own error/limit callbacks (wired in [VoiceCaptureSession.start]);
 *  - a checkpoint every few seconds of the open segment, for recovery after a process death.
 * Everything is torn down as soon as the session goes idle. Not unit-tested (needs a device).
 */
class VoiceCaptureController(context: Context) {
    private val appContext = context.applicationContext
    private val draftsDir = File(appContext.filesDir, "voice-drafts")
    val store = VoiceDraftStore(draftsDir)

    val session = VoiceCaptureSession(
        newRecorder = { onStopped -> VoiceRecorder(appContext, draftsDir, onStopped) },
        store = store,
        join = { first, second ->
            val out = File(draftsDir, "voice-${System.currentTimeMillis()}-joined.ogg")
            out.writeBytes(OggOpusRemux.concat(first.readBytes(), second.readBytes()))
            out
        },
        salvage = { f -> f.writeBytes(OggOpusRemux.remuxSalvaging(f.readBytes())) },
    )

    val state: StateFlow<VoiceCaptureState> get() = session.state

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val audioManager = appContext.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private var focusRequest: AudioFocusRequest? = null
    private var noisyReceiver: BroadcastReceiver? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private var ticker: Job? = null
    private var serviceStarted = false

    init {
        scope.launch {
            var active = false
            session.state.collect { st ->
                val nowActive = st.phase != VoiceCapturePhase.IDLE
                if (nowActive && !active) engage() else if (!nowActive && active) release()
                active = nowActive
            }
        }
    }

    /** `false` if the microphone could not be opened. [base]: continue an existing draft. */
    fun start(roomId: String, base: StagedVoiceNote? = null): Boolean = session.start(roomId, base)

    private fun engage() {
        // Service first: it makes the microphone legal while the app is in the background. If the
        // OS refuses to start it (rare), the recording simply continues without it.
        serviceStarted = runCatching {
            ContextCompat.startForegroundService(appContext, Intent(appContext, VoiceRecordingService::class.java))
        }.isSuccess
        runCatching {
            val pm = appContext.getSystemService(Context.POWER_SERVICE) as PowerManager
            wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "eri:voice-recording").apply { acquire(WAKE_LOCK_MILLIS) }
        }
        runCatching {
            val req = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                .setAudioAttributes(
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                        .build(),
                )
                .setOnAudioFocusChangeListener { change ->
                    if (change == AudioManager.AUDIOFOCUS_LOSS || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) session.interrupt()
                }
                .build()
            focusRequest = req
            // A refusal (a call is ringing, say) is not a reason to refuse recording: the listener
            // above still reports a later loss.
            audioManager.requestAudioFocus(req)
        }
        runCatching {
            val receiver = object : BroadcastReceiver() {
                override fun onReceive(context: Context?, intent: Intent?) { session.interrupt() }
            }
            ContextCompat.registerReceiver(
                appContext, receiver, IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY), ContextCompat.RECEIVER_NOT_EXPORTED,
            )
            noisyReceiver = receiver
        }
        ticker = scope.launch {
            while (isActive) {
                delay(CHECKPOINT_MILLIS)
                runCatching { session.checkpoint() }
                runCatching { if (wakeLock?.isHeld == false) wakeLock?.acquire(WAKE_LOCK_MILLIS) }
            }
        }
    }

    private fun release() {
        ticker?.cancel(); ticker = null
        noisyReceiver?.let { r -> runCatching { appContext.unregisterReceiver(r) } }
        noisyReceiver = null
        focusRequest?.let { r -> runCatching { audioManager.abandonAudioFocusRequest(r) } }
        focusRequest = null
        runCatching { if (wakeLock?.isHeld == true) wakeLock?.release() }
        wakeLock = null
        if (serviceStarted) runCatching { appContext.stopService(Intent(appContext, VoiceRecordingService::class.java)) }
        serviceStarted = false
    }

    private companion object {
        const val CHECKPOINT_MILLIS = 3_000L
        const val WAKE_LOCK_MILLIS = 15 * 60 * 1000L
    }
}
