// SPDX-License-Identifier: AGPL-3.0-only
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
import android.media.MediaRecorder
import android.os.ParcelFileDescriptor
import android.os.Process
import android.util.Log
import io.github.enricof64.eri.phone.domain.AudioLevel
import io.github.enricof64.eri.phone.domain.CaptureMode
import io.github.enricof64.eri.phone.domain.ShellChat
import io.github.enricof64.eri.phone.domain.Adts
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

    @Volatile private var paused = false

    override fun start(file: ParcelFileDescriptor, listener: IRecorderListener): Int {
        val out = file
        stop()
        stopMeterNow()
        val opened = open()
        if (opened == null) {
            runCatching { out.close() }
            return CaptureMode.FAILED.code
        }
        val (mode, inputs) = opened
        running = true
        paused = false
        worker = thread(name = "eri-call-recorder") { loop(mode, inputs, out, listener) }
        return mode.code
    }

    /**
     * VoIP of another app (§189.27). The shell holds CAPTURE_AUDIO_OUTPUT, so AudioPlaybackCapture
     * on the voice-communication usage gets the remote side; VOICE_COMMUNICATION gets the own
     * voice. Both are 16 kHz mono and mixed to one track (the two apps' streams have no fixed
     * left/right meaning). Falls back to VOICE_COMMUNICATION alone (which on some devices already
     * carries both sides for the shell), else MIC.
     */
    override fun startVoip(file: ParcelFileDescriptor, listener: IRecorderListener): Int {
        stop()
        stopMeterNow()
        val inputs = openVoip()
        if (inputs.isEmpty()) { runCatching { file.close() }; return CaptureMode.FAILED.code }
        running = true; paused = false
        worker = thread(name = "eri-voip-recorder") { voipLoop(inputs, file, listener) }
        return CaptureMode.MIXED.code
    }

    /**
     * The sources for a VoIP call of another app (§189.27). The shell holds CAPTURE_AUDIO_OUTPUT,
     * so REMOTE_SUBMIX captures everything the device plays — during a call that is the other
     * side's voice — with no MediaProjection and no user consent; VOICE_COMMUNICATION captures
     * the own voice. (AudioPlaybackCapture on USAGE_VOICE_COMMUNICATION would be more precise but
     * needs a MediaProjection token; building one in the shell without consent is not done here.)
     * Falls back to VOICE_COMMUNICATION alone, then MIC. The streams are SUMMED into one track.
     */
    @SuppressLint("MissingPermission")
    private fun openVoip(): List<AudioRecord> {
        val remote = started(record(MediaRecorder.AudioSource.REMOTE_SUBMIX))
        val mine = started(record(MediaRecorder.AudioSource.VOICE_COMMUNICATION))
        return when {
            remote != null && mine != null -> listOf(remote, mine)
            mine != null -> listOf(mine)
            remote != null -> listOf(remote)
            else -> listOfNotNull(started(record(MediaRecorder.AudioSource.MIC)))
        }
    }

    /** Reads every VoIP input, sums them to mono, writes one track (crash-safe ADTS, G12). */
    private fun voipLoop(inputs: List<AudioRecord>, out: ParcelFileDescriptor, listener: IRecorderListener) {
        val frame = RATE / 50
        val bufs = Array(inputs.size) { ShortArray(frame) }
        val pcm = ShortArray(frame)
        var frames = 0L
        var error: String? = null
        var enc: AdtsWriter? = null
        try {
            enc = AdtsWriter(out, 1)
            var peak = 0f
            while (running) {
                for (k in inputs.indices) {
                    var got = 0; var idle = 0
                    while (got < frame && running) {
                        val n = inputs[k].read(bufs[k], got, frame - got, AudioRecord.READ_NON_BLOCKING)
                        if (n < 0) throw IllegalStateException("read $n")
                        if (n == 0) { if (++idle > 400) throw IllegalStateException("no audio for 2 s"); Thread.sleep(5) } else idle = 0
                        got += n
                    }
                }
                if (!running) break
                for (i in 0 until frame) {
                    var sum = 0
                    for (k in inputs.indices) sum += bufs[k][i]
                    pcm[i] = sum.coerceIn(-32768, 32767).toShort()
                }
                if (!paused) enc.write(pcm, frame, eos = false)
                frames++
                peak = maxOf(peak, AudioLevel.of(pcm, 0, frame, 1))
                if (frames % 3 == 0L) { runCatching { listener.onLevels(if (paused) 0f else peak, if (paused) 0f else peak) }; peak = 0f }
            }
            enc.write(pcm, 0, eos = true)
        } catch (e: Exception) {
            Log.w(TAG, "voip recording stopped", e); error = e.message ?: e.javaClass.simpleName
        } finally {
            inputs.forEach { runCatching { it.stop() }; it.release() }
            runCatching { enc?.close() }; runCatching { out.close() }
            running = false
            runCatching { listener.onStopped(frames * 20, error) }
        }
    }

    /** Oneway (G12): never blocks the caller; the worker drains and closes the file. */
    override fun stop() {
        running = false
        worker?.join(3_000)
        worker = null
    }

    @Volatile private var metering = false
    private var meterWorker: Thread? = null

    override fun startMeter(listener: IRecorderListener): Int {
        if (running) return CaptureMode.FAILED.code
        stopMeterNow()
        val (mode, inputs) = open() ?: return CaptureMode.FAILED.code
        metering = true
        meterWorker = thread(name = "eri-call-meter") { meterLoop(mode, inputs, listener) }
        return mode.code
    }

    override fun stopMeter() { metering = false }

    private fun stopMeterNow() {
        metering = false
        meterWorker?.join(1_000)
        meterWorker = null
    }

    /** §189.30: read + measure only. No encoder, no file: nothing of the call is kept. */
    private fun meterLoop(mode: CaptureMode, inputs: List<AudioRecord>, listener: IRecorderListener) {
        val frame = RATE / 50
        val buf = Array(inputs.size) { ShortArray(frame) }
        var frames = 0L
        var error: String? = null
        var youPeak = 0f
        var themPeak = 0f
        var idleTicks = 0
        try {
            while (metering) {
                for (k in inputs.indices) {
                    var got = 0
                    var idle = 0
                    while (got < frame && metering) {
                        val n = inputs[k].read(buf[k], got, frame - got, AudioRecord.READ_NON_BLOCKING)
                        if (n < 0) throw IllegalStateException("read $n")
                        if (n == 0) { if (++idle > 400) throw IllegalStateException("no audio for 2 s"); Thread.sleep(5) } else idle = 0
                        got += n
                    }
                }
                if (!metering) break
                val you = AudioLevel.of(buf[0], 0, frame, 1)
                val them = if (mode == CaptureMode.SPLIT && inputs.size > 1) AudioLevel.of(buf[1], 0, frame, 1) else you
                youPeak = maxOf(youPeak, you); themPeak = maxOf(themPeak, them)
                if (++frames % 3 == 0L) {
                    runCatching { listener.onLevels(if (paused) 0f else youPeak, if (paused) 0f else themPeak) }
                    youPeak = 0f; themPeak = 0f
                }
                if (frames % 50 == 0L) { idleTicks = if (callIdle()) idleTicks + 1 else 0; if (idleTicks >= 2) break }
            }
        } catch (e: Exception) {
            error = e.message ?: e.javaClass.simpleName
        } finally {
            inputs.forEach { runCatching { it.stop() }; it.release() }
            metering = false
            runCatching { listener.onStopped(0, error) }
        }
    }

    /** G12: a held call is not recorded (its audio is the hold tone / silence of the other call). */
    override fun setPaused(pause: Boolean) { paused = pause }

    private fun mmTel(subId: Int): android.telephony.ims.ImsMmTelManager =
        ctx.getSystemService(android.telephony.ims.ImsManager::class.java)!!.getImsMmTelManager(subId)

    @android.annotation.SuppressLint("MissingPermission") // the shell holds READ_PRIVILEGED_PHONE_STATE
    override fun getWifiCalling(subId: Int): Int = runCatching {
        if (mmTel(subId).isVoWiFiSettingEnabled) 1 else 0
    }.getOrElse { Log.w(TAG, "wfc get refused: ${it.message}"); -1 }

    /**
     * `setVoWiFiSettingEnabled` is a system API (MODIFY_PHONE_STATE, which the shell holds): called
     * by reflection, as scrcpy-style shell tools do — a process started by app_process is not
     * subject to the app hidden-API checks. Any refusal = -1, and nothing was changed.
     */
    override fun setWifiCalling(subId: Int, enabled: Boolean): Int = runCatching {
        val m = mmTel(subId)
        m.javaClass.getMethod("setVoWiFiSettingEnabled", Boolean::class.javaPrimitiveType).invoke(m, enabled); 0
    }.getOrElse { Log.w(TAG, "wfc set refused: ${it.message}"); -1 }

    /**
     * §189.27: which app is on a VoIP call now. Reads the active recording configurations from
     * the system AudioManager (the shell sees other apps' client package, redacted for a normal
     * app) and returns the first non-system one using a communication / mic source.
     */
    override fun activeVoipApp(): String? = runCatching {
        val am = ctx.getSystemService(android.media.AudioManager::class.java)
        am.activeRecordingConfigurations.firstNotNullOfOrNull { cfg ->
            val src = cfg.clientAudioSource
            if (src != MediaRecorder.AudioSource.VOICE_COMMUNICATION && src != MediaRecorder.AudioSource.MIC &&
                src != MediaRecorder.AudioSource.VOICE_RECOGNITION) return@firstNotNullOfOrNull null
            // getClientPackageName is @hide: read it reflectively
            val pkg = runCatching { cfg.javaClass.getMethod("getClientPackageName").invoke(cfg) as? String }.getOrNull()
            pkg?.takeIf { it.isNotBlank() && it != "com.android.shell" && !it.startsWith("android") }
        }
    }.onFailure { Log.w(TAG, "activeVoipApp refused: ${it.message}") }.getOrNull()

    override fun openChatInUser(uri: String, pkg: String, userId: Int): Int {
        if (!ShellChat.allowed(uri, pkg, userId)) return -1
        return runCatching {
            val p = ProcessBuilder(ShellChat.command(uri, pkg, userId)).redirectErrorStream(true).start()
            if (p.waitFor(10, java.util.concurrent.TimeUnit.SECONDS)) p.exitValue() else { p.destroy(); -1 }
        }.getOrDefault(-1)
    }

    override fun openWhatsAppCall(row: String, mime: String, pkg: String): Int {
        if (!ShellChat.callAllowed(row, mime, pkg)) return -1
        return runCatching {
            val p = ProcessBuilder(ShellChat.callCommand(row, mime, pkg)).redirectErrorStream(true).start()
            if (p.waitFor(10, java.util.concurrent.TimeUnit.SECONDS)) p.exitValue() else { p.destroy(); -1 }
        }.getOrDefault(-1)
    }

    override fun destroy() {
        stop()
        stopMeterNow()
        exitProcess(0)
    }

    /**
     * Reads with READ_NON_BLOCKING (One UI's read() can block forever when the call drops),
     * writes ADTS AAC frame by frame (a crash or a kill leaves a playable file up to the last
     * frame, unlike MP4 whose index is written at the end), and falls back from SPLIT to
     * MIXED when one direction stays digitally silent while the other has audio (some modems
     * open both sources and feed only one).
     */
    private fun loop(startMode: CaptureMode, startInputs: List<AudioRecord>, out: ParcelFileDescriptor, listener: IRecorderListener) {
        var inputs = startInputs
        var mixed = startMode == CaptureMode.MIXED
        val frame = RATE / 50 // 20 ms
        val mono = Array(2) { ShortArray(frame) }
        val pcm = ShortArray(frame * 2) // always stereo out: mixed audio goes to both channels
        var frames = 0L
        var error: String? = null
        var enc: AdtsWriter? = null
        val silence = SilenceWatch()
        var idleChecks = 0
        try {
            enc = AdtsWriter(out, 2)
            var youPeak = 0f
            var themPeak = 0f
            while (running) {
                for (k in inputs.indices) {
                    var got = 0
                    var idle = 0
                    while (got < frame && running) {
                        val n = inputs[k].read(mono[k], got, frame - got, AudioRecord.READ_NON_BLOCKING)
                        if (n < 0) throw IllegalStateException("read $n")
                        if (n == 0) { if (++idle > 400) throw IllegalStateException("no audio for 2 s"); Thread.sleep(5) } else idle = 0
                        got += n
                    }
                }
                if (!running) break
                if (mixed) for (i in 0 until frame) { pcm[2 * i] = mono[0][i]; pcm[2 * i + 1] = mono[0][i] }
                else for (i in 0 until frame) { pcm[2 * i] = mono[0][i]; pcm[2 * i + 1] = mono[1][i] }
                if (!mixed && silence.feed(mono[0], mono[1], frame)) {
                    // one side silent for 8 s while the other talks: reopen as VOICE_CALL
                    Log.i(TAG, "split capture gives one silent side: falling back to mixed")
                    inputs.forEach { runCatching { it.stop() }; it.release() }
                    inputs = listOfNotNull(started(record(MediaRecorder.AudioSource.VOICE_CALL)))
                    if (inputs.isEmpty()) throw IllegalStateException("mixed fallback refused")
                    mixed = true
                    continue
                }
                if (!paused) enc.write(pcm, pcm.size, eos = false)
                frames++
                // §189.31: the recording ends with the call even when ERI is not bound (Android
                // Auto binds its own in-call UI instead): two idle checks a second apart
                if (frames % 50 == 0L) {
                    idleChecks = if (callIdle()) idleChecks + 1 else 0
                    if (idleChecks >= 2) { Log.i(TAG, "call over (telephony idle): recording ends"); break }
                }
                val you = AudioLevel.of(pcm, 0, pcm.size, 2)
                val them = if (!mixed) AudioLevel.of(pcm, 1, pcm.size, 2) else you
                youPeak = maxOf(youPeak, you); themPeak = maxOf(themPeak, them)
                if (frames % 3 == 0L) {
                    runCatching { listener.onLevels(if (paused) 0f else youPeak, if (paused) 0f else themPeak) }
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

    /** Telephony says no call at all (null/unknown = not idle: never cut a recording on doubt). */
    @Suppress("DEPRECATION")
    private fun callIdle(): Boolean = runCatching {
        ctx.getSystemService(android.telephony.TelephonyManager::class.java)?.callState == android.telephony.TelephonyManager.CALL_STATE_IDLE
    }.getOrDefault(false)

    /** G12: 8 s of exact zeros on one side while the other is not silent. */
    private class SilenceWatch {
        private var zeroUp = 0; private var zeroDown = 0; private var seen = 0
        fun feed(up: ShortArray, down: ShortArray, n: Int): Boolean {
            if (seen > 500) return false // decided after the first ~10 s
            seen++
            val u = (0 until n).all { up[it].toInt() == 0 }
            val d = (0 until n).all { down[it].toInt() == 0 }
            if (u && !d) zeroUp++ else if (d && !u) zeroDown++
            return zeroUp >= 400 || zeroDown >= 400
        }
    }

    /** PCM → AAC-LC with MediaCodec → ADTS frames appended to the file (crash-safe, G12). */
    private class AdtsWriter(out: ParcelFileDescriptor, private val channels: Int) {
        private val codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_AUDIO_AAC)
        private val stream = java.io.FileOutputStream(out.fileDescriptor)
        private val fd = out.fileDescriptor
        private val info = MediaCodec.BufferInfo()
        private var ptsUs = 0L
        private var sinceSync = 0
        private val header = ByteArray(7)
        private var chunk = ByteArray(4096)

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
                    o >= 0 -> {
                        val config = info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG != 0
                        if (!config && info.size > 0) {
                            val b = codec.getOutputBuffer(o)!!
                            b.position(info.offset); b.limit(info.offset + info.size)
                            if (chunk.size < info.size) chunk = ByteArray(info.size)
                            b.get(chunk, 0, info.size)
                            Adts.header(info.size, RATE, channels, header)
                            stream.write(header); stream.write(chunk, 0, info.size)
                            // fsync about every 2 s: what is written survives a kill
                            if (++sinceSync >= 30) { runCatching { fd.sync() }; sinceSync = 0 }
                        }
                        codec.releaseOutputBuffer(o, false)
                        if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) return
                    }
                    else -> Unit // INFO_OUTPUT_FORMAT_CHANGED: nothing to do for ADTS
                }
            }
        }

        fun close() {
            runCatching { codec.stop() }; codec.release()
            runCatching { stream.flush(); fd.sync() }
        }
    }

    private companion object {
        const val TAG = "EriCallRecorder"
        const val RATE = 16_000
    }
}
