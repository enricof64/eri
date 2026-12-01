// SPDX-License-Identifier: AGPL-3.0-only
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
 *
 * WhatsApp-style review-before-send (feature request): elapsed time and amplitude feed
 * [io.github.enricof64.eri.messaggi.ui.ConversationScreen]'s live recording indicator via
 * [elapsedActiveMillis]/[currentAmplitude]; [pause]/[resume] back the optional mid-recording
 * pause ("addirittura mettere in pausa" — the request's own secondary, nice-to-have ask).
 *
 * **[stopAndFinish] runs the file through [OggOpusRemux] before handing it back** (bug found
 * live 2026-11-12): this recorder's native OGG/Opus muxer writes every page's granule position
 * one packet too low and never marks the real last page as end-of-stream — confirmed against an
 * actually-delivered, actually-broken note (see [OggOpusRemux]'s own doc for exactly how this
 * was confirmed, and for a correction of this PR's own first, wrong theory that it was a
 * pause/resume-specific collision). This app's own playback ([WaveformExtractor],
 * `MediaExtractor`/`MediaCodec`-based) is lenient enough to never have noticed; WhatsApp's own
 * decoder on the receiving end is not, and refuses the whole file. See [OggOpusRemux]'s own doc
 * for why the fix lives there rather than in a different capture pipeline, and [pause]'s own doc
 * for why this also closes out that function's previously-unverified risk.
 */
class VoiceRecorder(
    private val context: Context,
    /** Where segment files are written. Not the OS cache: a segment may be the only copy of what
     * the owner said (see [VoiceCaptureSession]), so it must not be evictable. */
    private val cacheDir: File,
    /** Called (on whatever thread MediaRecorder reports from) when the platform recorder says it
     * stopped by itself: an error, or a duration/size limit. The session then keeps what exists. */
    private val onInterrupted: () -> Unit = {},
) : SegmentRecorder {
    private var recorder: MediaRecorder? = null
    private var outputFile: File? = null
    // Pause/resume-aware elapsed time: a plain `System.currentTimeMillis() - startedAtMillis`
    // (what this class used before review-before-send) would count time spent PAUSED as part of
    // the recording's own duration, inflating both the `info.duration` sent on the wire and the
    // too-short-recording floor below. [ActiveTimeAccumulator] is a separate, Android-free class
    // (see its own doc) precisely so this bookkeeping is unit-testable at all — this class itself
    // is not, for the same "needs a real MediaRecorder" reason [WaveformExtractor.decode] is not.
    private val activeTime = ActiveTimeAccumulator()

    /** `false` if a recording is already in progress, or if `MediaRecorder` itself refuses to
     * start (no microphone, another app holding it exclusively, ...) — the caller shows an error
     * instead of a silently-dead record button. Does NOT check `RECORD_AUDIO` itself: the caller
     * (see [io.github.enricof64.eri.messaggi.ui.ConversationScreen]) only ever calls this after
     * the runtime permission is already granted — asking here too would be a second, redundant
     * source of truth for the same check. */
    override fun start(): Boolean {
        if (recorder != null) return false
        cacheDir.mkdirs()
        val file = File(cacheDir, "voice-${System.currentTimeMillis()}.ogg")
        val rec = MediaRecorder(context)
        return try {
            rec.apply {
                setAudioSource(MediaRecorder.AudioSource.MIC)
                setOutputFormat(MediaRecorder.OutputFormat.OGG)
                setAudioEncoder(MediaRecorder.AudioEncoder.OPUS)
                setOutputFile(file.absolutePath)
                setOnErrorListener { _, _, _ -> onInterrupted() }
                setOnInfoListener { _, what, _ -> if (what in MEDIA_INFO_LIMITS) onInterrupted() }
                prepare()
                start()
            }
            recorder = rec
            outputFile = file
            activeTime.start()
            true
        } catch (e: Exception) {
            runCatching { rec.release() }
            file.delete()
            false
        }
    }

    override fun currentFile(): File? = outputFile

    /** Pauses an in-progress recording in place (feature request: "addirittura mettere in pausa
     * e poi riascoltarlo" — WhatsApp's own mid-recording pause) using `MediaRecorder.pause()`
     * (API 24+, well within this module's `minSdk` 31) rather than stop+concatenate: the OGG/Opus
     * container muxes a paused-then-resumed recording into one continuous file on its own, so a
     * second encoder pass is unneeded complexity if the native call behaves. This was flagged as
     * NOT verified against a real microphone when first written. The 2026-11-12 incident was
     * first suspected to be exactly that risk landing (a pause/resume-boundary collision); the
     * real file behind it turned out to be a plain, never-paused recording with a uniform packet
     * stream — the actual defects [OggOpusRemux] fixes on the way out in [stopAndFinish] (every
     * page's granule one packet low, no end-of-stream flag anywhere) are properties of how
     * `MediaRecorder.stop()` writes any file, pause/resume or not. Every recording this class
     * produces now goes through that fix regardless, so this function's own originally-unverified
     * risk is covered either way — it just isn't the confirmed cause. `pause`/[resume]
     * are guarded by the same "never crash the record button" `try/catch` as [start]/
     * [stopAndFinish], so a platform misbehaviour here surfaces as "pause silently did nothing"
     * (the caller's own toggle simply does not flip), never a crash. `false` while nothing is
     * recording, or already paused. */
    override fun pause(): Boolean {
        val rec = recorder ?: return false
        if (activeTime.isRunning.not()) return false
        return try {
            rec.pause()
            activeTime.pause()
            true
        } catch (e: Exception) {
            false
        }
    }

    /** Resumes a [pause]d recording — see that function's own doc. `false` while nothing is
     * recording, or not currently paused. */
    override fun resume(): Boolean {
        val rec = recorder ?: return false
        if (activeTime.isRunning) return false
        return try {
            rec.resume()
            activeTime.resume()
            true
        } catch (e: Exception) {
            false
        }
    }

    /** Elapsed ACTIVE recording time (excludes any time spent [pause]d) — `0` while nothing is
     * recording. Polled every ~100-150ms by [io.github.enricof64.eri.messaggi.ui.ConversationScreen]'s
     * live indicator (feature request, Part A point 1), same cadence as [currentAmplitude]. */
    override fun elapsedActiveMillis(): Long = if (recorder == null) 0L else activeTime.elapsedMillis()

    /** The live amplitude since the LAST call to this method (feature request, Part A point 2) —
     * a thin wrapper over `MediaRecorder.getMaxAmplitude()`, which is designed for exactly this
     * polling use (each call returns the peak since the previous one and resets), kept here so
     * [io.github.enricof64.eri.messaggi.ui.ConversationScreen] never touches the raw
     * [MediaRecorder] directly. `0` while nothing is recording, or on the (undocumented but
     * real) `IllegalStateException` the platform can throw if this races a `stop()`/`release()`
     * from another call — never a crash either way. */
    override fun currentAmplitude(): Int {
        val rec = recorder ?: return 0
        return runCatching { rec.maxAmplitude }.getOrDefault(0)
    }

    /** Stops recording and returns the file + its ACTIVE duration (excludes paused time, see
     * [activeTime]'s own doc), or `null` for: nothing was recording, a too-short recording (a
     * fast tap-and-release — `MIN_DURATION_MILLIS` is a usability floor, not a technical one,
     * checked against active time so pausing immediately after starting cannot be used to dodge
     * it), `MediaRecorder.stop()` itself throwing (documented behaviour of the platform API for
     * a recording with essentially no data — "no crash" per spec means catching exactly this, not
     * avoiding it by construction), or [OggOpusRemux.remux] (or the file I/O around it) itself
     * throwing on the file this recorder just produced (see that object's own doc for why this
     * round added it: a bug found live 2026-11-12 where this recorder's native OGG/Opus muxer
     * writes every page's granule position one packet too low and never marks the real last page
     * as end-of-stream — invisible to this app's own lenient playback path but enough for a
     * strict reference decoder to refuse the file outright, which is what WhatsApp's own decoder
     * on the receiving end was doing). A remux failure is treated exactly like `stop()` failing:
     * this is this app's OWN recorder's OWN output, so a file [OggOpusRemux] cannot make sense of
     * is not a case worth guessing at — same "wrong-but-plausible is worse than an honest
     * failure" stance as [WaveformExtractor]'s own doc, and it means never sending the
     * already-known-broken bytes as a fallback. The output file is deleted in every `null` case;
     * nothing partial or broken is ever left in [cacheDir] or handed to the caller. */
    override fun stopAndFinish(): Pair<File, Long>? {
        val rec = recorder ?: return null
        val file = outputFile
        val durationMillis = activeTime.elapsedMillis()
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
        // A recorder that died (stop() throwing) may still have left a usable file: the remux
        // below salvages whatever complete pages are on disk. Only a file that is empty or too
        // short to matter is dropped; never audio the owner may still want.
        if (file == null || file.length() <= 0L || durationMillis < MIN_DURATION_MILLIS) {
            file?.delete()
            return null
        }
        // Both the remux itself and writing its result back are inside this one `try`: a failure
        // writing the fixed bytes back (a full cache disk, say) must drop the file exactly like a
        // parse failure does, never leave a half-written or still-broken file behind for the
        // caller to pick up.
        return try {
            val remuxed = if (stopped) OggOpusRemux.remux(file.readBytes()) else OggOpusRemux.remuxSalvaging(file.readBytes())
            file.writeBytes(remuxed)
            file to durationMillis
        } catch (e: Exception) {
            file.delete()
            null
        }
    }

    /** Discards an in-progress (or paused) recording (the owner backed out) — same "stop can throw"
     * guard as [stopAndFinish], but the result is thrown away either way. The recorder is always
     * released (the microphone is freed) and the temp file always deleted; the elapsed-time
     * bookkeeping is reset so a stale value can never leak into the next recording. Returns
     * `true` if there was a recording to discard, `false` for a no-op. */
    override fun cancel(): Boolean {
        val rec = recorder ?: return false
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
        activeTime.reset()
        return true
    }

    private companion object {
        const val MIN_DURATION_MILLIS = 400L
        // MEDIA_RECORDER_INFO_MAX_DURATION_REACHED (800) / MAX_FILESIZE_REACHED (801): the recorder stopped itself.
        val MEDIA_INFO_LIMITS = 800..801
    }
}

/**
 * Pure elapsed-ACTIVE-time accumulator for a pause/resume-capable recording — no `android.*`
 * import, deliberately: this is the one piece of [VoiceRecorder]'s pause/resume bookkeeping a
 * plain JVM unit test can exercise without a real [MediaRecorder] (see [VoiceRecorder]'s own
 * class doc on why the rest of it cannot be, in this module with no Robolectric/mockk — see the
 * README). [nowMillis] is injected (not a bare `System.currentTimeMillis()` call) so a test never
 * depends on real wall-clock timing, same reasoning [AudioPlaybackController]'s own `delay`-based
 * ticker does NOT need, since that one is Compose-state-driven rather than duration-arithmetic.
 */
internal class ActiveTimeAccumulator(private val nowMillis: () -> Long = System::currentTimeMillis) {
    private var accumulatedMillis = 0L
    private var segmentStartMillis = 0L

    /** `true` while actively accumulating time (recording and not paused); `false` once [pause]
     * has been called and before the matching [resume]. */
    var isRunning: Boolean = false
        private set

    fun start() {
        accumulatedMillis = 0L
        segmentStartMillis = nowMillis()
        isRunning = true
    }

    fun pause() {
        if (!isRunning) return
        accumulatedMillis += nowMillis() - segmentStartMillis
        isRunning = false
    }

    fun resume() {
        if (isRunning) return
        segmentStartMillis = nowMillis()
        isRunning = true
    }

    /** Back to the pristine "nothing recorded" state (used when a recording is discarded). */
    fun reset() {
        accumulatedMillis = 0L
        segmentStartMillis = 0L
        isRunning = false
    }

    fun elapsedMillis(): Long = if (isRunning) accumulatedMillis + (nowMillis() - segmentStartMillis) else accumulatedMillis
}
