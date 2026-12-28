// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net.lowdata

/**
 * Opus packet framing (RFC 6716 section 3), just what the low-data uplink needs: the platform encoder gives one 20 ms packet at a
 * time, and the server wants about 60 ms per WebSocket message (every message costs ~70 bytes of WebSocket/TLS/TCP headers, which
 * at 20 ms would be more than the audio itself). Frames of the same configuration are packed into one «code 3» packet, which is a
 * standard Opus packet any decoder reads.
 */
object OpusPackets {
    /** Packs 2..48 single-frame packets (code 0) of the same TOC configuration into one VBR code-3 packet; null when they cannot be packed. */
    fun pack(frames: List<ByteArray>): ByteArray? {
        if (frames.isEmpty() || frames.any { it.isEmpty() }) return null
        if (frames.size == 1) return frames[0]
        if (frames.size > 48) return null
        val toc = frames[0][0].toInt() and 0xFF
        if (toc and 0x03 != 0) return null                       // already a multi-frame packet
        if (frames.any { (it[0].toInt() and 0xFF) != toc }) return null  // different config or stereo flag: send apart
        val out = ArrayList<Byte>()
        out += ((toc and 0xFC) or 0x03).toByte()
        out += (0x80 or frames.size).toByte()                    // VBR, no padding, M frames
        for (i in 0 until frames.size - 1) {
            val n = frames[i].size - 1
            if (n < 252) out += n.toByte() else { out += (252 + (n and 3)).toByte(); out += ((n - (252 + (n and 3))) shr 2).toByte() }
        }
        for (f in frames) for (i in 1 until f.size) out += f[i]
        return out.toByteArray()
    }

    /** The frames inside a packet (each returned with its own TOC), or null when it is not well formed. Supports codes 0 and 3 (what [pack] writes). */
    fun unpack(packet: ByteArray): List<ByteArray>? {
        if (packet.isEmpty()) return null
        val toc = packet[0].toInt() and 0xFF
        return when (toc and 0x03) {
            0 -> listOf(packet)
            3 -> {
                if (packet.size < 2) return null
                val b = packet[1].toInt() and 0xFF
                val m = b and 0x3F
                if (b and 0x40 != 0 || b and 0x80 == 0 || m == 0) return null   // padding / CBR: not written by pack()
                var pos = 2
                val lens = ArrayList<Int>()
                repeat(m - 1) {
                    if (pos >= packet.size) return null
                    val b0 = packet[pos++].toInt() and 0xFF
                    if (b0 < 252) lens += b0 else {
                        if (pos >= packet.size) return null
                        lens += 4 * (packet[pos++].toInt() and 0xFF) + b0
                    }
                }
                val remaining = packet.size - pos - lens.sum()
                if (remaining < 0) return null
                lens += remaining
                val base = ((toc and 0xFC)).toByte()
                lens.map { n ->
                    val f = ByteArray(n + 1); f[0] = base
                    packet.copyInto(f, 1, pos, pos + n); pos += n; f
                }
            }
            else -> null
        }
    }
}
