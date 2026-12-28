// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

/** Reads the size of a JPEG from its header (the SOF marker), without decoding anything: the PDF writer needs width and height only. */
object Jpeg {
    class Size(val width: Int, val height: Int)

    fun size(b: ByteArray): Size? {
        if (b.size < 4 || b[0] != 0xFF.toByte() || b[1] != 0xD8.toByte()) return null
        var i = 2
        while (i + 3 < b.size) {
            if (b[i] != 0xFF.toByte()) { i++; continue }
            val m = b[i + 1].toInt() and 255
            if (m == 0xFF) { i++; continue } // fill byte
            if (m == 0xD8 || m == 0x01 || m in 0xD0..0xD7) { i += 2; continue } // markers without a length
            val len = ((b[i + 2].toInt() and 255) shl 8) or (b[i + 3].toInt() and 255)
            if (len < 2) return null
            val isSof = m in 0xC0..0xCF && m != 0xC4 && m != 0xC8 && m != 0xCC
            if (isSof) {
                if (i + 9 > b.size) return null
                val h = ((b[i + 5].toInt() and 255) shl 8) or (b[i + 6].toInt() and 255)
                val w = ((b[i + 7].toInt() and 255) shl 8) or (b[i + 8].toInt() and 255)
                return if (w > 0 && h > 0) Size(w, h) else null
            }
            if (m == 0xDA) return null // start of scan reached with no frame header: damaged
            i += 2 + len
        }
        return null
    }
}
