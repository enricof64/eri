// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net.lowdata

import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.transform
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** One Opus encoder, mono 16 kHz, voip, ~16 kbit/s. Platform code (MediaCodec on Android). Not thread-safe: [LowDataTransport] serialises. */
interface OpusEncoder {
    /** Feeds PCM16 samples and returns the packets that are ready (the platform codec makes 20 ms packets). */
    fun encode(pcm: ShortArray): List<ByteArray>
    /** The packets still inside at the end of a turn. */
    fun flush(): List<ByteArray>
    /** A new turn starts with fresh codec state. */
    fun reset()
    fun release()
}

/** One Opus decoder: packet in, PCM16 mono at 24 kHz out (empty while the decoder primes). */
interface OpusDecoder {
    fun decode(packet: ByteArray): ShortArray
    /** What the decoder still holds at the end of a turn (its tail), then it needs [reset] before the next one. */
    fun drain(): ShortArray
    fun reset()
    fun release()
}

interface OpusCodecs {
    /** Both codecs work on this phone (probed once; false is remembered for the process). */
    fun available(): Boolean
    fun encoder(): OpusEncoder
    fun decoder(): OpusDecoder
}

/**
 * The low-data profile (SPEC 1004) as a decorator of the assistant socket: the voice session above it keeps sending and receiving
 * PCM (16 kHz up, 24 kHz down) and never learns about Opus. It switches on only when the server's `ready.audio` says `low` AND both
 * legs are Opus; before that, and with an older server (no `ready.audio`), every byte passes untouched.
 *
 * Up: samples are cut into 60 ms chunks, silent chunks are dropped by [UplinkGate], the rest is encoded, and the platform codec's
 * 20 ms packets are packed back into 60 ms packets ([OpusPackets.pack]): one packet per WebSocket message. Down: between an
 * `audio_start` with `codec: opus` and its `audio_end` every binary message is one packet and is decoded to PCM.
 */
class LowDataTransport(
    private val inner: AssistTransport,
    private val codecs: OpusCodecs,
    private val log: (String) -> Unit = {},
) : AssistTransport {
    private var encoder: OpusEncoder? = null
    private var decoder: OpusDecoder? = null
    @Volatile private var lowIn = false
    @Volatile private var downOpus = false
    private val gate = UplinkGate()
    private val upLock = Mutex()
    private var pending = ShortArray(CHUNK * 2)
    private var pendingN = 0
    private val packets = ArrayList<ByteArray>()

    /** True once the server confirmed the low profile and both codecs are up. */
    val low: Boolean get() = lowIn

    override val incoming: Flow<AssistFrame> = inner.incoming.transform { f -> onFrame(f).forEach { emit(it) } }

    private fun onFrame(f: AssistFrame): List<AssistFrame> {
        when (f) {
            is AssistFrame.Message -> {
                val m = f.message
                when {
                    m is ServerMessage.Ready -> { if (m.audio?.lowDataUsable == true) enable() else disable() }
                    m is ServerMessage.AudioStart && lowIn -> {
                        downOpus = m.codec == "opus"
                        if (downOpus) decoder?.reset()
                    }
                    m is ServerMessage.AudioEnd -> {
                        val wasOpus = downOpus
                        downOpus = false
                        // the decoder's tail goes out BEFORE audio_end, or the last 40 ms of the sentence would be lost
                        val tail = if (wasOpus) runCatching { decoder?.drain() }.getOrNull() else null
                        return if (tail != null && tail.isNotEmpty()) listOf(AssistFrame.Audio(toBytes(tail)), f) else listOf(f)
                    }
                }
                return listOf(f)
            }
            is AssistFrame.Audio -> {
                if (!downOpus) return listOf(f)
                val dec = decoder ?: return emptyList()
                val pcm = try { dec.decode(f.pcm) } catch (e: Exception) { log("opus decode failed: ${e.javaClass.simpleName}"); return emptyList() }
                return if (pcm.isEmpty()) emptyList() else listOf(AssistFrame.Audio(toBytes(pcm)))
            }
        }
    }

    private fun enable() {
        if (lowIn) return
        try {
            encoder = codecs.encoder(); decoder = codecs.decoder(); lowIn = true
            log("low-data audio on")
        } catch (e: Exception) {
            // the server now expects Opus and we cannot make it: nothing sane to do on this connection; the next hello asks for standard
            log("low-data codecs failed to start: ${e.javaClass.simpleName}")
            releaseCodecs()
        }
    }

    private fun disable() { if (lowIn || encoder != null) releaseCodecs() }

    private fun releaseCodecs() {
        lowIn = false; downOpus = false
        encoder?.release(); decoder?.release(); encoder = null; decoder = null
    }

    override suspend fun send(message: ClientMessage) {
        if (lowIn) when (message) {
            is ClientMessage.AudioStart -> upLock.withLock { resetUp() }
            is ClientMessage.AudioEnd -> upLock.withLock { flushUp() }
            else -> Unit
        }
        inner.send(message)
    }

    override suspend fun sendAudio(pcm: ByteArray) {
        if (!lowIn) { inner.sendAudio(pcm); return }
        upLock.withLock {
            val enc = encoder ?: return
            val s = toShorts(pcm)
            if (pendingN + s.size > pending.size) pending = pending.copyOf(maxOf(pending.size * 2, pendingN + s.size))
            s.copyInto(pending, pendingN); pendingN += s.size
            while (pendingN >= CHUNK) {
                val chunk = pending.copyOfRange(0, CHUNK)
                pending.copyInto(pending, 0, CHUNK, pendingN); pendingN -= CHUNK
                if (gate.accept(chunk)) emit(enc.encode(chunk))
            }
        }
    }

    private suspend fun emit(fresh: List<ByteArray>) {
        packets += fresh
        while (packets.size >= FRAMES_PER_MESSAGE) {
            val group = packets.take(FRAMES_PER_MESSAGE)
            repeat(FRAMES_PER_MESSAGE) { packets.removeAt(0) }
            sendPacked(group)
        }
    }

    private suspend fun sendPacked(frames: List<ByteArray>) {
        val one = OpusPackets.pack(frames)
        if (one != null) inner.sendAudio(one) else frames.forEach { inner.sendAudio(it) }
    }

    private suspend fun flushUp() {
        val enc = encoder ?: return
        if (pendingN > 0) {
            val chunk = ShortArray(CHUNK); pending.copyInto(chunk, 0, 0, pendingN); pendingN = 0
            if (gate.accept(chunk)) emit(enc.encode(chunk))
        }
        emit(enc.flush())
        if (packets.isNotEmpty()) { val rest = packets.toList(); packets.clear(); sendPacked(rest) }
    }

    private fun resetUp() { pendingN = 0; packets.clear(); gate.reset(); encoder?.reset() }

    override suspend fun close() {
        releaseCodecs()
        inner.close()
    }

    private companion object {
        /** 60 ms at 16 kHz. */
        const val CHUNK = 960
        /** The platform encoder makes 20 ms packets. */
        const val FRAMES_PER_MESSAGE = 3

        fun toShorts(b: ByteArray): ShortArray = ShortArray(b.size / 2) { i -> ((b[2 * i].toInt() and 0xFF) or (b[2 * i + 1].toInt() shl 8)).toShort() }
        fun toBytes(s: ShortArray): ByteArray = ByteArray(s.size * 2).also { o -> for (i in s.indices) { o[2 * i] = s[i].toByte(); o[2 * i + 1] = (s[i].toInt() shr 8).toByte() } }
    }
}
