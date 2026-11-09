package io.github.enricof64.eri.phone.recording

import android.annotation.SuppressLint
import android.content.AttributionSource
import android.content.Context
import android.content.ContextWrapper
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.media.MediaMuxer
import android.media.MediaRecorder
import android.os.ParcelFileDescriptor
import android.os.Process
import android.util.Log
import io.github.enricof64.eri.phone.domain.AudioLevel
import io.github.enricof64.eri.phone.domain.CaptureMode
import io.github.enricof64.eri.phone.domain.ShellChat
import java.nio.ByteOrder
import kotlin.concurrent.thread
import kotlin.system.exitProcess

/**
 * The context the recorder presents to the audio policy: the identity of the
 * process it really runs as (the `shell` user under Shizuku started with ADB,
 * `root` under a rooted Shizuku). AudioRecord checks the package against the
 * uid, so the app's own package name would be refused here.
 */
private class ShellContext(base: Context) : ContextWrapper(base) {
    private val pkg = if (Process.myUid() == 0) "root" else "com.android.shell"
    override fun getOpPackageName(): String = pkg
    override fun getPackageName(): String = pkg
    override fun getAttributionSource(): AttributionSource = AttributionSource.Builder(Process.myUid()).setPackageName(pkg).build()
    override fun getApplicationContext(): Context = this
}

/**
 * ERI Telefono's call recorder (SPEC §189.8, EXPERIMENTAL), a Shizuku
 * UserService: Shizuku starts this class in its own process as the shell user,
 * which holds CAPTURE_AUDIO_OUTPUT — the permission that lets AudioRecord read
 * VOICE_UPLINK / VOICE_DOWNLINK / VOICE_CALL and bypass the «silence other
 * captures during a call» rule. It is a clean-room implementation of the
 * approach documented by scrcpy (Apache-2.0) and ShizuCallRecorder (GPL-3.0,
 * not copied: ERI is MIT).
 *
 * Output: AAC-LC in MP4, 16 kHz; stereo (left = you, right = them) when the
 * two directions can be captured separately, mono otherwise. Levels go back
 * to the app ~16 times a second: with SPLIT they are the real two voices.
 */
class CallRecorderService(context: Context) : ICallRecorder.Stub() {
    private val ctx = ShellContext(context)
    @Volatile private var running = false
    private var worker: Thread? = null

    @SuppressLint("MissingPermission") // runs as the shell user, which holds RECORD_AUDIO and CAPTURE_AUDIO_OUTPUT
    private fun record(source: Int): AudioRecord? = runCatching {
        val min = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        AudioRecord.Builder()
            .setContext(ctx)
            .setAudioSource(source)
            .setAudioFormat(
                AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT).setSampleRate(RATE)
                    .setChannelMask(AudioFormat.CHANNEL_IN_MONO).build(),
            )
            .setBufferSizeInBytes(maxOf(min * 4, RATE))
            .build()
            .takeIf { it.state == AudioRecord.STATE_INITIALIZED }
    }.onFailure { Log.w(TAG, "source $source refused: ${it.message}") }.getOrNull()

    private fun started(r: AudioRecord?): AudioRecord? {
        r ?: return null
        runCatching { r.startRecording() }
        if (r.recordingState == AudioRecord.RECORDSTATE_RECORDING) return r
        r.release()
        return null
    }

    /** SPLIT if both directions start, else MIXED, else nothing. */
    private fun open(): Pair<CaptureMode, List<AudioRecord>>? {
        val up = started(record(MediaRecorder.AudioSource.VOICE_UPLINK))
        val down = up?.let { started(record(MediaRecorder.AudioSource.VOICE_DOWNLINK)) }
        if (up != null && down != null) return CaptureMode.SPLIT to listOf(up, down)
        up?.let { it.stop(); it.release() }
        val mixed = started(record(MediaRecorder.AudioSource.VOICE_CALL)) ?: return null
        return CaptureMode.MIXED to listOf(mixed)
    }

    override fun start(file: ParcelFileDescriptor, listener: IRecorderListener): Int {
        val out = file
        stop()
        val opened = open()
        if (opened == null) {
            runCatching { out.close() }
            return CaptureMode.FAILED.code
        }
        val (mode, inputs) = opened
        running = true
        worker = thread(name = "eri-call-recorder") { loop(mode, inputs, out, listener) }
        return mode.code
    }

    override fun stop() {
        running = false
        worker?.join(3_000)
        worker = null
    }

    override fun openChatInUser(uri: String, pkg: String, userId: Int): Int {
        if (!ShellChat.allowed(uri, pkg, userId)) return -1
        return runCatching {
            val p = ProcessBuilder(ShellChat.command(uri, pkg, userId)).redirectErrorStream(true).start()
            if (p.waitFor(10, java.util.concurrent.TimeUnit.SECONDS)) p.exitValue() else { p.destroy(); -1 }
        }.getOrDefault(-1)
    }

    override fun destroy() {
        stop()
        exitProcess(0)
    }

    private fun loop(mode: CaptureMode, inputs: List<AudioRecord>, out: ParcelFileDescriptor, listener: IRecorderListener) {
        val channels = inputs.size
        val frame = RATE / 50 // 20 ms
        val mono = Array(channels) { ShortArray(frame) }
        val pcm = ShortArray(frame * channels)
        var frames = 0L
        var error: String? = null
        var enc: AacWriter? = null
        try {
            enc = AacWriter(out, channels)
            var youPeak = 0f
            var themPeak = 0f
            while (running) {
                for (k in 0 until channels) {
                    var got = 0
                    while (got < frame && running) {
                        val n = inputs[k].read(mono[k], got, frame - got)
                        if (n < 0) throw IllegalStateException("read $n")
                        got += n
                    }
                }
                for (i in 0 until frame) for (k in 0 until channels) pcm[i * channels + k] = mono[k][i]
                enc.write(pcm, pcm.size, eos = false)
                frames++
                val you = AudioLevel.of(pcm, 0, pcm.size, channels)
                val them = if (channels == 2) AudioLevel.of(pcm, 1, pcm.size, 2) else you
                youPeak = maxOf(youPeak, you); themPeak = maxOf(themPeak, them)
                if (frames % 3 == 0L) {
                    runCatching { listener.onLevels(youPeak, themPeak) }
                    youPeak = 0f; themPeak = 0f
                }
            }
            enc.write(pcm, 0, eos = true)
        } catch (e: Exception) {
            Log.w(TAG, "recording stopped", e)
            error = e.message ?: e.javaClass.simpleName
        } finally {
            inputs.forEach { runCatching { it.stop() }; it.release() }
            runCatching { enc?.close() }
            runCatching { out.close() }
            running = false
            runCatching { listener.onStopped(frames * 20, error) }
        }
    }

    /** PCM → AAC-LC → MP4 with MediaCodec + MediaMuxer (no third-party codec). */
    private class AacWriter(out: ParcelFileDescriptor, private val channels: Int) {
        private val codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_AUDIO_AAC)
        private val muxer = MediaMuxer(out.fileDescriptor, MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4)
        private val info = MediaCodec.BufferInfo()
        private var track = -1
        private var ptsUs = 0L

        init {
            val f = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_AAC, RATE, channels).apply {
                setInteger(MediaFormat.KEY_AAC_PROFILE, MediaCodecInfo.CodecProfileLevel.AACObjectLC)
                setInteger(MediaFormat.KEY_BIT_RATE, 32_000 * channels)
                setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, 16_384)
            }
            codec.configure(f, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            codec.start()
        }

        fun write(pcm: ShortArray, n: Int, eos: Boolean) {
            var tries = 0
            while (true) {
                val i = codec.dequeueInputBuffer(10_000)
                if (i >= 0) {
                    val buf = codec.getInputBuffer(i)!!.order(ByteOrder.nativeOrder())
                    buf.clear()
                    buf.asShortBuffer().put(pcm, 0, n)
                    codec.queueInputBuffer(i, 0, n * 2, ptsUs, if (eos) MediaCodec.BUFFER_FLAG_END_OF_STREAM else 0)
                    ptsUs += n / channels * 1_000_000L / RATE
                    break
                }
                drain(false)
                if (++tries > 50) throw IllegalStateException("encoder stuck")
            }
            drain(eos)
        }

        private fun drain(eos: Boolean) {
            var idle = 0
            while (true) {
                val o = codec.dequeueOutputBuffer(info, if (eos) 10_000 else 0)
                when {
                    o == MediaCodec.INFO_TRY_AGAIN_LATER -> if (!eos || ++idle > 100) return
                    o == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> { track = muxer.addTrack(codec.outputFormat); muxer.start() }
                    o >= 0 -> {
                        if (info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG != 0) info.size = 0
                        if (info.size > 0 && track >= 0) muxer.writeSampleData(track, codec.getOutputBuffer(o)!!, info)
                        codec.releaseOutputBuffer(o, false)
                        if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) return
                    }
                }
            }
        }

        fun close() {
            runCatching { codec.stop() }; codec.release()
            runCatching { if (track >= 0) muxer.stop() }; muxer.release()
        }
    }

    private companion object {
        const val TAG = "EriCallRecorder"
        const val RATE = 16_000
    }
}
