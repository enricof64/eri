// SPDX-License-Identifier: MPL-2.0
@file:OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)

package io.github.enricof64.eri.assist.voice

import io.github.enricof64.eri.shared.assist.voice.AudioCapture
import io.github.enricof64.eri.shared.assist.voice.AudioPlayback
import io.github.enricof64.eri.shared.assist.voice.EnergyVad
import io.github.enricof64.eri.shared.assist.voice.FrameChunker
import io.github.enricof64.eri.shared.assist.voice.MicPermissionState
import io.github.enricof64.eri.shared.assist.voice.OutputLevelTimeline
import io.github.enricof64.eri.shared.assist.voice.PlaybackReserve
import io.github.enricof64.eri.shared.assist.voice.Pcm
import io.github.enricof64.eri.shared.assist.voice.VoiceAudioKit
import io.github.enricof64.eri.shared.assist.voice.VoiceRouteControl
import io.github.enricof64.eri.shared.assist.voice.pcm16ToFloat
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.alloc
import kotlinx.cinterop.get
import kotlinx.cinterop.memScoped
import kotlinx.cinterop.pointed
import kotlinx.cinterop.ptr
import kotlinx.cinterop.set
import kotlinx.cinterop.value
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import platform.AVFAudio.AVAudioConverter
import platform.AVFAudio.AVAudioEngine
import platform.AVFAudio.AVAudioConverterInputStatus_HaveData
import platform.AVFAudio.AVAudioConverterInputStatus_NoDataNow
import platform.AVFAudio.AVAudioFormat
import platform.AVFAudio.AVAudioPCMBuffer
import platform.AVFAudio.AVAudioPCMFormatInt16
import platform.AVFAudio.AVAudioPlayerNode
import platform.AVFAudio.AVAudioPlayerNodeCompletionDataPlayedBack
import platform.Foundation.NSLock
import platform.Foundation.NSDate
import platform.Foundation.timeIntervalSince1970
import platform.darwin.dispatch_async
import platform.darwin.dispatch_queue_create

private const val CAPTURE_RATE = 16_000.0

/**
 * The microphone: the engine's input tap, converted by `AVAudioConverter` to
 * PCM16 mono 16 kHz (what the server's STT takes, as on Android) and cut into
 * exact frames of [frameSamples]. Voice processing (AEC, noise suppression) is
 * on the shared engine.
 */
internal class IosCapture(
    private val host: IosVoiceEngine,
    private val permission: IosMicPermission,
    private val log: (String) -> Unit,
) : AudioCapture {
    override fun frames(): Flow<ShortArray> = callbackFlow {
        if (permission.state() != MicPermissionState.GRANTED) throw IllegalStateException("permesso del microfono non concesso")
        val tap = MicTap(host, frameSamples, log) { frame -> trySend(frame) }
        tap.open()
        awaitClose { tap.close() }
    }
}

private class MicTap(
    private val host: IosVoiceEngine,
    frameSamples: Int,
    private val log: (String) -> Unit,
    private val onFrame: (ShortArray) -> Unit,
) {
    private val chunker = FrameChunker(frameSamples)
    private val out = AVAudioFormat(AVAudioPCMFormatInt16, CAPTURE_RATE, 1u, true)
    private var converter: AVAudioConverter? = null
    private var engine: AVAudioEngine? = null
    private val reinstall: () -> Unit = { install() }

    fun open() {
        engine = host.acquire(reinstall)
        try {
            install()
            host.start()
        } catch (t: Throwable) {
            close()
            throw t
        }
    }

    fun close() {
        val e = engine ?: return
        engine = null
        runCatching { e.inputNode.removeTapOnBus(0u) }
        host.release(reinstall)
    }

    private fun install() {
        val e = engine ?: return
        val input = e.inputNode
        // the old tap goes first: a tap left over with the previous format is an Objective-C exception
        input.removeTapOnBus(0u)
        converter = null
        val fmt = input.outputFormatForBus(0u)
        // an input with no channels or rate (no microphone, simulator) makes installTap raise
        // an Objective-C exception that Kotlin cannot catch: refuse before
        if (fmt.sampleRate <= 0.0 || fmt.channelCount == 0u) throw IllegalStateException("nessun ingresso audio disponibile")
        val conv = AVAudioConverter(fromFormat = fmt, toFormat = out)
            ?: throw IllegalStateException("formato del microfono non convertibile")
        converter = conv
        log("microfono: ${fmt.sampleRate.toInt()} Hz x${fmt.channelCount} -> 16000 Hz mono")
        input.installTapOnBus(0u, 1024u, fmt) { buf, _ ->
            if (buf != null) convert(buf)
        }
    }

    /** Runs on the audio thread of the tap, one buffer at a time. */
    private fun convert(buf: AVAudioPCMBuffer) {
        val conv = converter ?: return
        val inRate = buf.format.sampleRate
        if (inRate <= 0.0 || buf.frameLength == 0u) return
        // a buffer in another format than the converter was built for would raise inside AVAudioConverter
        if (inRate != conv.inputFormat.sampleRate || buf.format.channelCount != conv.inputFormat.channelCount) return
        val cap = (buf.frameLength.toDouble() * CAPTURE_RATE / inRate).toInt() + 64
        val dst = AVAudioPCMBuffer(out, cap.toUInt()) ?: return
        var supplied = false
        memScoped {
            val err = alloc<kotlinx.cinterop.ObjCObjectVar<platform.Foundation.NSError?>>()
            conv.convertToBuffer(dst, err.ptr) { _, status ->
                if (supplied) {
                    status!!.pointed.value = AVAudioConverterInputStatus_NoDataNow
                    null
                } else {
                    supplied = true
                    status!!.pointed.value = AVAudioConverterInputStatus_HaveData
                    buf
                }
            }
        }
        val n = dst.frameLength.toInt()
        val p = dst.int16ChannelData?.get(0) ?: return
        if (n == 0) return
        val shorts = ShortArray(n) { p[it] }
        chunker.push(shorts, n, onFrame)
    }
}

/**
 * The speaker: PCM16 mono chunks of the TTS (at the rate `audio_start`
 * announces, 24 kHz) scheduled on an `AVAudioPlayerNode`. Same behaviour as
 * Android's `TrackPlayback`: a reserve of 450 ms before the first sound (300 ms
 * after running dry), `stop()` throws everything away at once (barge-in),
 * `drain()` returns when the last sample has been played, the level and
 * [playedMs] follow what is really playing.
 */
internal class IosPlayback(private val host: IosVoiceEngine, private val log: (String) -> Unit) : AudioPlayback {
    private val lock = NSLock()
    private val queue = dispatch_queue_create("eri.tts.pump", null)
    private val player = AVAudioPlayerNode()
    private val timeline = OutputLevelTimeline()
    private val reserve = PlaybackReserve { rate }

    private var rate = 24_000
    private var format: AVAudioFormat? = null
    private var engine: AVAudioEngine? = null
    private var attached = false
    private var gen = 0
    private var scheduled = 0L
    private var completed = 0L
    private var answerStart = 0L
    private var playing = false
    private var ending = false
    private var held = false
    private var released = false

    override fun start(sampleRate: Int) {
        if (released) return
        var rebuild = false
        var acquire = false
        lock.lock()
        try {
            ending = false
            reserve.reset()
            answerStart = timeline.queuedFrames
            if (!(held && sampleRate == rate && attached)) {
                rate = sampleRate
                format = AVAudioFormat(standardFormatWithSampleRate = sampleRate.toDouble(), channels = 1u)
                rebuild = true
                acquire = !held
                held = true
            }
        } finally { lock.unlock() }
        if (!rebuild) return
        // the engine and the node graph are touched WITHOUT our lock: stopping or
        // detaching a player fires its completion handlers, which take it
        if (acquire) engine = host.acquire(reconnect)
        reconnectPlayer()
        runCatching { host.start() }.onFailure { log("voce: ${it.message}") }
    }

    private val reconnect: () -> Unit = { reconnectPlayer() }

    /** (Re)attaches the player to the shared engine with the answer's format. Must NOT be called with [lock] held. */
    private fun reconnectPlayer() {
        val e: AVAudioEngine?
        val f: AVAudioFormat?
        val was: Boolean
        lock.lock()
        try { e = engine; f = format; was = attached; attached = false; playing = false } finally { lock.unlock() }
        if (e == null || f == null) return
        if (was) runCatching { e.disconnectNodeOutput(player); e.detachNode(player) }
        e.attachNode(player)
        e.connect(player, e.mainMixerNode, f)
        lock.lock(); attached = true; lock.unlock()
    }

    override fun write(pcm: ByteArray) {
        if (released || pcm.size < 2) return
        val floats = pcm16ToFloat(pcm)
        val n = floats.size
        var g: Int
        var buf: AVAudioPCMBuffer?
        lock.lock()
        try {
            val f = format
            if (!attached || f == null) return
            buf = AVAudioPCMBuffer(f, n.toUInt()) ?: return
            buf.frameLength = n.toUInt()
            val ch = buf.floatChannelData?.get(0) ?: return
            for (i in 0 until n) ch[i] = floats[i]
            timeline.add(Pcm.toShorts(pcm), rate)
            scheduled += n
            g = gen
        } finally { lock.unlock() }
        // completion = the chunk has been PLAYED (not only taken by the mixer)
        player.scheduleBuffer(buf, null, 0u, AVAudioPlayerNodeCompletionDataPlayedBack) { _ ->
            lock.lock()
            try { if (g == gen) completed += n } finally { lock.unlock() }
            pumpAsync()
        }
        pumpAsync()
    }

    private fun pumpAsync() { dispatch_async(queue) { pump() } }

    /** Starts, pauses or lets play by the audio already scheduled (the reserve). */
    private fun pump() {
        lock.lock()
        try {
            if (!attached || released) return
            val buffered = scheduled - completed
            if (!playing) {
                if (reserve.shouldStart(buffered, ending)) {
                    if (!host.running) runCatching { host.start() }
                    if (host.running) { player.play(); playing = true; reserve.onStarted() }
                }
            } else if (reserve.shouldPause(buffered, ending)) {
                player.pause(); playing = false
                log("voce: riserva esaurita, riaccumulo (vuoti: ${reserve.underruns})")
            }
        } finally { lock.unlock() }
    }

    override suspend fun drain() {
        lock.lock(); ending = true; val g = gen; val total = scheduled; lock.unlock()
        pumpAsync()
        val deadline = nowMs() + 2_000 + total * 1000 / rate
        while (nowMs() < deadline) {
            lock.lock()
            val done = g != gen || completed >= scheduled
            lock.unlock()
            if (done) break
            delay(30)
        }
        // what the playback callback says is played still has to leave the speaker
        delay(60)
    }

    override fun stop() {
        val was: Boolean
        lock.lock()
        try {
            gen++
            scheduled = 0; completed = 0; answerStart = 0
            timeline.clear()
            reserve.reset()
            playing = false
            was = attached
        } finally { lock.unlock() }
        // outside the lock: stopping the node runs the pending completion handlers (they take it)
        if (was) player.stop()
    }

    /** Frames played so far: what completed, or the player's own clock when it is ahead of the chunk callbacks. */
    private fun playedFrames(): Long {
        var played = completed
        if (playing) {
            val t = player.lastRenderTime?.let { player.playerTimeForNodeTime(it) }
            if (t != null && t.sampleTimeValid) played = maxOf(played, minOf(t.sampleTime, scheduled))
        }
        return played
    }

    override fun level(): Float {
        lock.lock()
        try { return if (playing) timeline.level(playedFrames()) else 0f } finally { lock.unlock() }
    }

    override fun playedMs(): Long? {
        lock.lock()
        try {
            if (!attached) return null
            return ((minOf(playedFrames(), timeline.queuedFrames) - answerStart).coerceAtLeast(0L)) * 1000 / rate
        } finally { lock.unlock() }
    }

    override fun release() {
        stop()
        val e: AVAudioEngine?
        val was: Boolean
        val wasHeld: Boolean
        lock.lock()
        try {
            if (released) return
            released = true
            e = engine; was = attached; wasHeld = held
            attached = false; held = false; engine = null
        } finally { lock.unlock() }
        if (was) runCatching { e?.detachNode(player) }
        if (wasHeld) host.release(reconnect)
    }

    private fun nowMs(): Long = (NSDate().timeIntervalSince1970 * 1000).toLong()
}

/**
 * The phone's audio on iOS for a voice conversation: microphone, speaker and
 * system events (interruption, route) over one shared `AVAudioEngine`. Give
 * [kit] to `VoiceChatSession`. The VAD is the energy one: Silero (ONNX) is not
 * ported to iOS yet, and with voice processing on the energy VAD is what the
 * phone has, as in Android's fallback.
 */
class IosVoiceAudio(private val log: (String) -> Unit = {}) {
    private val host = IosVoiceEngine(log)
    val permission = IosMicPermission()

    /** The loudspeaker/earpiece button of the voice screen (the choice applies to the open conversation and the next ones). */
    val route: VoiceRouteControl get() = host.routeControl

    /**
     * A fresh set of ports for ONE conversation: its playback is dead after
     * `release` (called by `VoiceChatSession.end`), so each voice chat asks again.
     */
    fun kit(): VoiceAudioKit {
        val playback = IosPlayback(host, log)
        return VoiceAudioKit(
            capture = IosCapture(host, permission, log),
            vad = EnergyVad(),
            playback = playback,
            system = host.events,
            canRecord = { permission.state() == MicPermissionState.GRANTED },
            release = { playback.release() },
        )
    }
}
