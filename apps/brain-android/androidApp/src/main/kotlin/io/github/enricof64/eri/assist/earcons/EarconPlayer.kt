// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.earcons

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaPlayer
import android.util.Log
import java.io.File

/**
 * Plays one earcon at a time (SPEC brain-assist §41).
 *
 * A cue is a bit of ERI's voice, so it goes out exactly like ERI's voice:
 * - while the pill's microphone is open the phone is in communication mode
 *   ([io.github.enricof64.eri.assist.voice.CommunicationRoute]) and ERI's answers play
 *   as `USAGE_VOICE_COMMUNICATION` (TrackPlayback): the cue uses the same
 *   usage, so it comes out of the same device at the same volume and the
 *   phone's echo canceller, which uses that stream as its reference, keeps the
 *   cue out of the microphone;
 * - otherwise (the preview in Profili, a cue after the microphone closed)
 *   `USAGE_ASSISTANT`, the media-like stream ERI's spoken answers would use
 *   without a call mode.
 * Neither stream follows the ringer: with the phone on silent or vibrate the
 * cues play whenever ERI's voice does. Do Not Disturb is checked before a cue
 * by [EarconDriver] (§41.6: silenced under DND unless the person turned that
 * off), not here: the preview in Profili is an explicit tap and always plays.
 *
 * - Transient focus with ducking: music under the cue gets quieter, not paused.
 * - [play]'s volume (0..1) scales the cue on top of the stream volume.
 *
 * Every failure is swallowed and logged: a cue must never break the pill.
 */
class EarconPlayer(context: Context) {
    private val app = context.applicationContext
    private val am = app.getSystemService(AudioManager::class.java)
    private val lock = Any()
    private var current: MediaPlayer? = null
    private var focus: AudioFocusRequest? = null

    /** The attributes of ERI's voice right now (see the class comment). */
    private fun attributes(): AudioAttributes {
        val call = runCatching { am?.mode == AudioManager.MODE_IN_COMMUNICATION }.getOrDefault(false)
        return AudioAttributes.Builder()
            .setUsage(if (call) AudioAttributes.USAGE_VOICE_COMMUNICATION else AudioAttributes.USAGE_ASSISTANT)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build()
    }

    /** Starts [file] and returns its length in ms, or null when nothing plays (volume 0, unreadable file). */
    fun play(file: File, volume: Float): Long? {
        if (volume <= 0f) return null
        return synchronized(lock) {
            stopLocked()
            try {
                val attrs = attributes()
                val mp = MediaPlayer()
                mp.setAudioAttributes(attrs)
                mp.setDataSource(file.path)
                mp.prepare()
                val v = volume.coerceIn(0f, 1f)
                mp.setVolume(v, v)
                mp.setOnCompletionListener { done(it) }
                mp.setOnErrorListener { p, _, _ -> done(p); true }
                val f = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
                    .setAudioAttributes(attrs)
                    .setWillPauseWhenDucked(false)
                    .build()
                runCatching { am?.requestAudioFocus(f) }
                focus = f
                mp.start()
                current = mp
                mp.duration.toLong().takeIf { it > 0 } ?: 1_500L
            } catch (e: Exception) {
                Log.w(TAG, "earcon not played: ${e.message}")
                stopLocked()
                null
            }
        }
    }

    /** Stops the cue now (the user started talking, ERI speaks, the pill closes). */
    fun stop() = synchronized(lock) { stopLocked() }

    fun release() = stop()

    private fun done(p: MediaPlayer) = synchronized(lock) {
        if (current === p) stopLocked() else runCatching { p.release() }
    }

    private fun stopLocked() {
        val p = current
        current = null
        if (p != null) {
            runCatching { if (p.isPlaying) p.stop() }
            runCatching { p.release() }
        }
        focus?.let { f -> runCatching { am?.abandonAudioFocusRequest(f) } }
        focus = null
    }

    private companion object {
        const val TAG = "BrainEarcons"
    }
}
