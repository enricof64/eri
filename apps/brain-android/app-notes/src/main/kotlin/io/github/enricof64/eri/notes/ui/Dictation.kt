package io.github.enricof64.eri.notes.ui

import android.content.Context
import android.media.MediaRecorder
import java.io.File

/**
 * Records the voice for a dictation (AAC in an MP4 container, mono 16 kHz, what
 * the server's speech-to-text takes as is). One recording at a time; the file
 * lives in the cache and is deleted once read.
 */
class DictationRecorder(private val context: Context) {
    private var recorder: MediaRecorder? = null
    private var file: File? = null

    val recording: Boolean get() = recorder != null

    fun start() {
        stopAndDiscard()
        val f = File(context.cacheDir, "dictation.m4a").apply { delete() }
        val r = MediaRecorder(context).apply {
            setAudioSource(MediaRecorder.AudioSource.VOICE_RECOGNITION)
            setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
            setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
            setAudioChannels(1)
            setAudioSamplingRate(16_000)
            setAudioEncodingBitRate(48_000)
            setMaxDuration(5 * 60 * 1000)
            setOutputFile(f.absolutePath)
            prepare()
            start()
        }
        recorder = r
        file = f
    }

    /** The recorded bytes (null if nothing usable was recorded). */
    fun stop(): ByteArray? {
        val r = recorder ?: return null
        recorder = null
        val ok = runCatching { r.stop() }.isSuccess
        r.release()
        val f = file
        file = null
        val bytes = if (ok) f?.takeIf { it.length() > 0 }?.readBytes() else null
        f?.delete()
        return bytes
    }

    fun stopAndDiscard() {
        recorder?.let { r -> runCatching { r.stop() }; r.release() }
        recorder = null
        file?.delete()
        file = null
    }
}
