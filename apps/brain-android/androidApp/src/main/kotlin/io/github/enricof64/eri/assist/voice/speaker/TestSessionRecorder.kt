// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.voice.speaker

import android.content.ContentValues
import android.content.Context
import android.os.Environment
import android.os.SystemClock
import android.provider.MediaStore
import android.util.Log
import io.github.enricof64.eri.shared.assist.voice.AudioCapture
import io.github.enricof64.eri.shared.assist.voice.Pcm
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.onEach
import java.io.File
import java.io.RandomAccessFile
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * «Registra sessione di test»: while it is on, everything the microphone hears in an Assist
 * session is written to a WAV (16 kHz mono) on the phone, with a text log of what the voice
 * logic did, with times. When the session ends both files are copied to Download/ERI-voce-test/
 * and kept in the app's own folder (30 days) so the person can send them to the server on purpose
 * («Invia al server», SPEC §850.7). Nothing is uploaded by the recorder itself. It is meant to be
 * replayed by `scripts/voice-eval`. The log carries turn ids, times and scores, no transcript.
 */
class TestSessionRecorder(private val context: Context, private val onSaved: () -> Unit = {}) {
    private val dir = sessionsDir(context)
    private val stamp = SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(Date())
    private val wavFile = File(dir, "voce-$stamp.wav")
    private val logFile = File(dir, "voce-$stamp.log.txt")
    private val t0 = SystemClock.elapsedRealtime()
    private var out: RandomAccessFile? = null
    private var bytes = 0L

    @Synchronized fun frame(f: ShortArray) {
        val o = out ?: RandomAccessFile(wavFile, "rw").also { it.setLength(0); it.write(ByteArray(44)); out = it }
        val b = Pcm.toBytes(f)
        o.write(b)
        bytes += b.size
    }

    @Synchronized fun log(line: String) {
        runCatching { logFile.appendText("+${SystemClock.elapsedRealtime() - t0}ms $line\n") }
    }

    @Synchronized fun finish() {
        val o = out
        if (o != null) {
            runCatching {
                o.seek(0)
                o.write(header(bytes))
                o.close()
            }
            out = null
        }
        if (wavFile.isFile) export(wavFile, "audio/wav")
        if (logFile.isFile) export(logFile, "text/plain")
        runCatching { onSaved() }
    }

    private fun header(dataBytes: Long): ByteArray {
        fun le(v: Long, n: Int) = ByteArray(n) { ((v shr (8 * it)) and 0xFF).toByte() }
        return "RIFF".toByteArray() + le(36 + dataBytes, 4) + "WAVEfmt ".toByteArray() + le(16, 4) + le(1, 2) + le(1, 2) +
            le(16_000, 4) + le(32_000, 4) + le(2, 2) + le(16, 2) + "data".toByteArray() + le(dataBytes, 4)
    }

    private fun export(src: File, mime: String) {
        runCatching {
            val values = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, src.name)
                put(MediaStore.Downloads.MIME_TYPE, mime)
                put(MediaStore.Downloads.RELATIVE_PATH, "${Environment.DIRECTORY_DOWNLOADS}/$FOLDER")
            }
            val uri = context.contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: return
            context.contentResolver.openOutputStream(uri)?.use { o -> src.inputStream().use { it.copyTo(o) } }
            Log.i(TAG, "test session saved: Download/$FOLDER/${src.name}")
        }.onFailure { Log.w(TAG, "test session not exported: ${it.message}") }
    }

    companion object {
        const val FOLDER = "ERI-voce-test"

        /** The app's own copy of the sessions (not backed up, not cleared by the OS): what «Invia al server» reads. */
        fun sessionsDir(context: Context): File = File(context.noBackupFilesDir, "voice-test").apply { mkdirs() }
        private const val TAG = "BrainVoice"
    }
}

/** Wraps the real microphone and copies every frame to the recorder. */
class RecordingCapture(private val inner: AudioCapture, private val recorder: TestSessionRecorder) : AudioCapture {
    override val sampleRate: Int get() = inner.sampleRate
    override val frameSamples: Int get() = inner.frameSamples
    override fun frames(): Flow<ShortArray> = inner.frames().onEach { recorder.frame(it) }
}
