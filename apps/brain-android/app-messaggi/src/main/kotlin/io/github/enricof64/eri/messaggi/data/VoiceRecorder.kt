package io.github.enricof64.eri.messaggi.data

import android.content.Context
import android.media.MediaRecorder
import java.io.File

/**
 * Records a voice note to OGG container / Opus codec (P1 point 5) — the one format that is
 * fully supported ("level 2") by BOTH bridges' advertised voice capability (verified live,
 * 2026-11-09, in each bridge's own `com.beeper.room_features`): mautrix-whatsapp only reaches
 * level 2 for `audio/ogg; codecs=opus` (plain `audio/ogg` with no codec annotation is level 0,
 * unsupported there); mautrix-gmessages (SMS/RCS) accepts ogg too, though only at level 1
 * (partial — its own preferred mimetype is `audio/mp4`). Recording one universal format rather
 * than branching the whole recorder by [io.github.enricof64.eri.messaggi.domain.RoomSource] was
 * the chosen trade-off: WhatsApp gets full support, SMS/RCS a working-but-not-ideal voice note,
 * against one recording pipeline instead of two.
 *
 * `MediaRecorder.OutputFormat.OGG`/`AudioEncoder.OPUS` are both API 29+ — this module's `minSdk`
 * is 31 (see `build-logic/.../BrainBuild.kt`), so no fallback branch is needed.
 */
class VoiceRecorder(private val context: Context, private val cacheDir: File) {
    private var recorder: MediaRecorder? = null
    private var outputFile: File? = null
    private var startedAtMillis: Long = 0L

    /** `false` if a recording is already in progress, or if `MediaRecorder` itself refuses to
     * start (no microphone, another app holding it exclusively, ...) — the caller shows an error
     * instead of a silently-dead record button. Does NOT check `RECORD_AUDIO` itself: the caller
     * (see [io.github.enricof64.eri.messaggi.ui.ConversationScreen]) only ever calls this after
     * the runtime permission is already granted — asking here too would be a second, redundant
     * source of truth for the same check. */
    fun start(): Boolean {
        if (recorder != null) return false
        val file = File(cacheDir, "voice-${System.currentTimeMillis()}.ogg")
        val rec = MediaRecorder(context)
        return try {
            rec.apply {
                setAudioSource(MediaRecorder.AudioSource.MIC)
                setOutputFormat(MediaRecorder.OutputFormat.OGG)
                setAudioEncoder(MediaRecorder.AudioEncoder.OPUS)
                setOutputFile(file.absolutePath)
                prepare()
                start()
            }
            recorder = rec
            outputFile = file
            startedAtMillis = System.currentTimeMillis()
            true
        } catch (e: Exception) {
            runCatching { rec.release() }
            file.delete()
            false
        }
    }

    /** Stops recording and returns the file + its duration, or `null` for: nothing was
     * recording, a too-short recording (a fast tap-and-release — `MIN_DURATION_MILLIS` is a
     * usability floor, not a technical one), or `MediaRecorder.stop()` itself throwing
     * (documented behaviour of the platform API for a recording with essentially no data — "no
     * crash" per spec means catching exactly this, not avoiding it by construction). The output
     * file is deleted in every `null` case; nothing partial is ever left in [cacheDir]. */
    fun stopAndFinish(): Pair<File, Long>? {
        val rec = recorder ?: return null
        val file = outputFile
        val durationMillis = System.currentTimeMillis() - startedAtMillis
        recorder = null
        outputFile = null
        val stopped = try {
            rec.stop()
            true
        } catch (e: RuntimeException) {
            false
        } finally {
            runCatching { rec.release() }
        }
        if (!stopped || file == null || file.length() <= 0L || durationMillis < MIN_DURATION_MILLIS) {
            file?.delete()
            return null
        }
        return file to durationMillis
    }

    /** Discards an in-progress recording (Enrico backed out) — same "stop can throw" guard as
     * [stopAndFinish], but the result is thrown away either way. */
    fun cancel() {
        val rec = recorder ?: return
        recorder = null
        try {
            rec.stop()
        } catch (e: RuntimeException) {
            // Expected for a near-zero-length recording — nothing to recover, we are discarding
            // it anyway.
        } finally {
            runCatching { rec.release() }
        }
        outputFile?.delete()
        outputFile = null
    }

    private companion object {
        const val MIN_DURATION_MILLIS = 400L
    }
}
