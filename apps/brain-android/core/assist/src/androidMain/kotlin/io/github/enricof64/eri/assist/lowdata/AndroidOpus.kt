// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.lowdata

import android.content.Context
import android.media.MediaCodec
import android.media.MediaCodecList
import android.media.MediaFormat
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.util.Log
import io.github.enricof64.eri.shared.net.lowdata.LinkInfo
import io.github.enricof64.eri.shared.net.lowdata.OpusCodecs
import io.github.enricof64.eri.shared.net.lowdata.OpusDecoder
import io.github.enricof64.eri.shared.net.lowdata.OpusEncoder
import java.nio.ByteBuffer
import java.nio.ByteOrder

private const val TAG = "EriLowData"
private const val OPUS = "audio/opus" // MediaFormat.MIMETYPE_AUDIO_OPUS, spelled out for older compileSdk lint

/**
 * Opus through Android's own MediaCodec (the platform has an Opus encoder and decoder since Android 10: no native library, no extra
 * licence). The encoder is mono 16 kHz at 16 kbit/s and returns 20 ms packets; the decoder is mono and outputs 48 kHz, which is
 * halved to the 24 kHz the voice session plays. Everything is defensive: a phone whose codecs do not start answers [available] false
 * and simply never asks the server for the low profile. Logcat tag `EriLowData`.
 */
class AndroidOpusCodecs(@Suppress("unused") private val context: Context) : OpusCodecs {
    override fun available(): Boolean = probe

    override fun encoder(): OpusEncoder = MediaCodecOpusEncoder()
    override fun decoder(): OpusDecoder = MediaCodecOpusDecoder()

    companion object {
        /** Probed once per process: both directions exist and a codec of each can be created and started. */
        private val probe: Boolean by lazy {
            runCatching {
                val infos = MediaCodecList(MediaCodecList.ALL_CODECS).codecInfos
                val enc = infos.any { it.isEncoder && it.supportedTypes.any { t -> t.equals(OPUS, true) } }
                val dec = infos.any { !it.isEncoder && it.supportedTypes.any { t -> t.equals(OPUS, true) } }
                if (!enc || !dec) { Log.i(TAG, "no platform Opus codec (encoder=$enc decoder=$dec)"); return@runCatching false }
                MediaCodecOpusEncoder().apply { release() }
                MediaCodecOpusDecoder().apply { release() }
                true
            }.onFailure { Log.w(TAG, "Opus codec probe failed: ${it.javaClass.simpleName}") }.getOrDefault(false)
        }
    }
}

/** The link the call is about to use, for the low-data choice (cellular, metered, roaming). Every app that ships this declares ACCESS_NETWORK_STATE; a missing grant is caught below. */
@android.annotation.SuppressLint("MissingPermission")
object LinkProbe {
    fun read(context: Context): LinkInfo = runCatching {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        val caps = cm.getNetworkCapabilities(cm.activeNetwork)
        LinkInfo(
            cellular = caps?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true,
            metered = cm.isActiveNetworkMetered,
            roaming = caps != null && !caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_ROAMING),
            weak = caps != null && LinkInfo.isWeak(caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED), caps.linkDownstreamBandwidthKbps),
        )
    }.getOrDefault(LinkInfo(cellular = false, metered = false, roaming = false))
}

private class MediaCodecOpusEncoder : OpusEncoder {
    private var codec: MediaCodec = create()
    private var ptsUs = 0L

    private fun create(): MediaCodec {
        val c = MediaCodec.createEncoderByType(OPUS)
        val f = MediaFormat.createAudioFormat(OPUS, 16_000, 1).apply {
            setInteger(MediaFormat.KEY_BIT_RATE, 16_000)
            setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, 8_192)
        }
        c.configure(f, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
        c.start()
        ptsUs = 0
        return c
    }

    override fun encode(pcm: ShortArray): List<ByteArray> {
        val out = ArrayList<ByteArray>()
        val bytes = ByteBuffer.allocate(pcm.size * 2).order(ByteOrder.LITTLE_ENDIAN).also { b -> pcm.forEach { b.putShort(it) } }.array()
        var off = 0
        while (off < bytes.size) {
            val i = codec.dequeueInputBuffer(20_000)
            if (i < 0) { drain(out, 0); continue }
            val buf = codec.getInputBuffer(i) ?: break
            buf.clear()
            val n = minOf(buf.remaining(), bytes.size - off)
            buf.put(bytes, off, n)
            codec.queueInputBuffer(i, 0, n, ptsUs, 0)
            ptsUs += n / 2L * 1_000_000L / 16_000L
            off += n
            drain(out, 0)
        }
        drain(out, 5_000)
        return out
    }

    private fun drain(out: MutableList<ByteArray>, waitUs: Long): Boolean {
        val info = MediaCodec.BufferInfo()
        var eos = false
        while (true) {
            val o = codec.dequeueOutputBuffer(info, waitUs)
            if (o < 0) break
            val cfg = info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG != 0
            if (!cfg && info.size > 0) {
                val b = codec.getOutputBuffer(o)!!
                b.position(info.offset); b.limit(info.offset + info.size)
                out += ByteArray(info.size).also { b.get(it) }
            }
            if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) eos = true
            codec.releaseOutputBuffer(o, false)
            if (eos) break
        }
        return eos
    }

    override fun flush(): List<ByteArray> {
        val out = ArrayList<ByteArray>()
        runCatching {
            val i = codec.dequeueInputBuffer(20_000)
            if (i >= 0) codec.queueInputBuffer(i, 0, 0, ptsUs, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
            var tries = 0
            while (!drain(out, 10_000) && ++tries < 10) Unit
        }.onFailure { Log.w(TAG, "encoder flush failed: ${it.javaClass.simpleName}") }
        return out
    }

    /** A fresh codec per turn: simplest way to restart after an end-of-stream. */
    override fun reset() { runCatching { codec.stop(); codec.release() }; codec = create() }

    override fun release() { runCatching { codec.stop() }; runCatching { codec.release() } }
}

private class MediaCodecOpusDecoder : OpusDecoder {
    private var codec: MediaCodec = create()
    private var ptsUs = 0L

    private fun le(v: Long, n: Int): ByteArray = ByteArray(n) { ((v shr (8 * it)) and 0xFF).toByte() }

    private fun create(): MediaCodec {
        val c = MediaCodec.createDecoderByType(OPUS)
        val head = ByteBuffer.allocate(19).order(ByteOrder.LITTLE_ENDIAN).apply {
            put("OpusHead".toByteArray()); put(1); put(1)      // version, mono
            putShort(PRE_SKIP.toShort()); putInt(24_000); putShort(0); put(0)
        }
        val f = MediaFormat.createAudioFormat(OPUS, 48_000, 1).apply {
            setByteBuffer("csd-0", ByteBuffer.wrap(head.array()))
            setByteBuffer("csd-1", ByteBuffer.wrap(le(PRE_SKIP * 1_000_000_000L / 48_000L, 8)))
            setByteBuffer("csd-2", ByteBuffer.wrap(le(80_000_000L, 8)))
        }
        c.configure(f, null, null, 0)
        c.start()
        ptsUs = 0
        return c
    }

    override fun decode(packet: ByteArray): ShortArray {
        val i = codec.dequeueInputBuffer(20_000)
        if (i < 0) return ShortArray(0)
        val buf = codec.getInputBuffer(i) ?: return ShortArray(0)
        buf.clear(); buf.put(packet)
        codec.queueInputBuffer(i, 0, packet.size, ptsUs, 0)
        ptsUs += 40_000
        return collect(20_000)
    }

    override fun drain(): ShortArray {
        val i = codec.dequeueInputBuffer(20_000)
        if (i >= 0) codec.queueInputBuffer(i, 0, 0, ptsUs, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
        return collect(30_000)
    }

    /** All decoded PCM that is ready (48 kHz), halved to 24 kHz. */
    private fun collect(waitUs: Long): ShortArray {
        val info = MediaCodec.BufferInfo()
        val parts = ArrayList<ShortArray>()
        var wait = waitUs
        while (true) {
            val o = codec.dequeueOutputBuffer(info, wait)
            wait = 0
            if (o < 0) break
            if (info.size > 0) {
                val b = codec.getOutputBuffer(o)!!
                b.position(info.offset); b.limit(info.offset + info.size); b.order(ByteOrder.LITTLE_ENDIAN)
                val s = ShortArray(info.size / 2); b.asShortBuffer().get(s)
                parts += s
            }
            val end = info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0
            codec.releaseOutputBuffer(o, false)
            if (end) break
        }
        val all = ShortArray(parts.sumOf { it.size }); var p = 0
        parts.forEach { it.copyInto(all, p); p += it.size }
        return Downsample.halve(all)
    }

    override fun reset() { runCatching { codec.stop(); codec.release() }; codec = create() }
    override fun release() { runCatching { codec.stop() }; runCatching { codec.release() } }

    private companion object { const val PRE_SKIP = 312 }
}

/** 48 kHz -> 24 kHz by averaging neighbours: a crude low-pass that is plenty for speech at 16 kbit/s. */
object Downsample {
    fun halve(s: ShortArray): ShortArray = ShortArray(s.size / 2) { i -> ((s[2 * i] + s[2 * i + 1]) / 2).toShort() }
}
