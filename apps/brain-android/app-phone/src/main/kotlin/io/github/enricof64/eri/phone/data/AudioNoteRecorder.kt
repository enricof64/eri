// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.MediaRecorder
import android.util.Log
import java.io.File

/**
 * The audio note: a short AAC (M4A) recording of the owner's voice AFTER the call (the call is over, the microphone is free).
 * The file is not recognised on the phone: the server transcribes it (`POST /v1/calls/notes`). Mono 16 kHz at 32 kbit/s is
 * plenty for speech and keeps a minute under 250 kB, so the upload is cheap on a bad network.
 */
class AudioNoteRecorder(private val context: Context) {
    private var rec: MediaRecorder? = null
    private var file: File? = null
    private var startedAt = 0L

    fun hasPermission(): Boolean = context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    val running: Boolean get() = rec != null

    /** Starts into [target]; false = no permission or the microphone is busy. */
    fun start(target: File): Boolean {
        if (rec != null || !hasPermission()) return false
        return runCatching {
            target.parentFile?.mkdirs()
            val r = MediaRecorder(context)
            r.setAudioSource(MediaRecorder.AudioSource.MIC)
            r.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
            r.setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
            r.setAudioChannels(1)
            r.setAudioSamplingRate(16_000)
            r.setAudioEncodingBitRate(32_000)
            r.setOutputFile(target.absolutePath)
            r.prepare()
            r.start()
            rec = r; file = target; startedAt = System.currentTimeMillis()
            true
        }.getOrElse { Log.w(TAG, "start failed", it); release(delete = true); false }
    }

    /** 0..1: how loud it is now, for the level meter. */
    fun level(): Float = runCatching { ((rec?.maxAmplitude ?: 0) / 12_000f).coerceIn(0f, 1f) }.getOrDefault(0f)

    fun elapsedMs(): Long = if (rec != null) System.currentTimeMillis() - startedAt else 0

    /** Stops and keeps the file; returns it with the length, or null when the recorder produced nothing. */
    fun stop(): Pair<File, Long>? {
        val f = file ?: return null
        val ms = elapsedMs()
        val ok = runCatching { rec?.stop() }.isSuccess
        release(delete = !ok)
        return if (ok && f.isFile && f.length() > 0) f to ms else null
    }

    /** Drops what is being recorded. */
    fun cancel() { release(delete = true) }

    private fun release(delete: Boolean) {
        runCatching { rec?.reset() }
        runCatching { rec?.release() }
        rec = null
        if (delete) file?.let { runCatching { it.delete() } }
        file = null
    }

    private companion object { const val TAG = "EriAudioNote" }
}
