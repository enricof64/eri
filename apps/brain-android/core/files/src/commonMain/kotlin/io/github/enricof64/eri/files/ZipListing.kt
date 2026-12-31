// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/**
 * The names inside a ZIP archive, read from its central directory with no ZIP library (Kotlin/Native has no `java.util.zip`).
 * Pure Kotlin over a ranged reader, so the same code lists a file on the phone and is tested on the JVM. It reads only the tail of
 * the file (the end record, then the directory), never the compressed data. ZIP64 sizes and counts are followed; an archive that is
 * not a ZIP (a `.gz`, a damaged file) answers null.
 */
object ZipListing {
    /** At most this many names, as on Android. */
    const val MAX_NAMES = 2000
    private const val EOCD_SIG = 0x06054b50L
    private const val EOCD64_LOCATOR_SIG = 0x07064b50L
    private const val EOCD64_SIG = 0x06064b50L
    private const val CENTRAL_SIG = 0x02014b50L
    /** The end record is 22 bytes plus a comment of at most 65535. */
    private const val TAIL = 22 + 65_535
    /** A directory larger than this is not read (a hostile or broken archive). */
    private const val MAX_DIRECTORY = 16L shl 20

    /** [read] returns up to `length` bytes from `offset` (fewer at the end of the file, empty past it). */
    fun names(size: Long, read: (offset: Long, length: Int) -> ByteArray): List<String>? = try {
        parse(size, read)
    } catch (e: IndexOutOfBoundsException) { null }

    private fun parse(size: Long, read: (Long, Int) -> ByteArray): List<String>? {
        if (size < 22) return null
        val tailStart = maxOf(0L, size - TAIL)
        val tail = read(tailStart, (size - tailStart).toInt())
        var e = tail.size - 22
        while (e >= 0 && u32(tail, e) != EOCD_SIG) e--
        if (e < 0) return null
        var total = u16(tail, e + 10).toLong()
        var dirSize = u32(tail, e + 12)
        var dirOffset = u32(tail, e + 16)
        // ZIP64: the 32-bit fields hold 0xFFFFFFFF and the real ones sit in the record the locator points to
        if ((total == 0xFFFFL || dirSize == 0xFFFFFFFFL || dirOffset == 0xFFFFFFFFL) && e >= 20 && u32(tail, e - 20) == EOCD64_LOCATOR_SIG) {
            val at = u64(tail, e - 20 + 8)
            val rec = read(at, 56)
            if (rec.size < 56 || u32(rec, 0) != EOCD64_SIG) return null
            total = u64(rec, 32); dirSize = u64(rec, 40); dirOffset = u64(rec, 48)
        }
        if (total == 0L) return emptyList()
        if (dirSize <= 0 || dirSize > MAX_DIRECTORY || dirOffset < 0 || dirOffset + dirSize > size) return null
        val dir = read(dirOffset, dirSize.toInt())
        if (dir.size.toLong() != dirSize) return null
        val out = ArrayList<String>()
        var p = 0
        while (p + 46 <= dir.size && out.size < MAX_NAMES && out.size < total) {
            if (u32(dir, p) != CENTRAL_SIG) return if (out.isEmpty()) null else out
            val flags = u16(dir, p + 8)
            val nameLen = u16(dir, p + 28)
            val extraLen = u16(dir, p + 30)
            val commentLen = u16(dir, p + 32)
            if (p + 46 + nameLen > dir.size) return null
            // names are UTF-8 when bit 11 is set; the legacy code page is not guessed, bytes above 127 are kept as they come
            out += dir.decodeToString(p + 46, p + 46 + nameLen)
            if ((flags and 0x800) == 0 && out.last().any { it == '�' }) out[out.size - 1] = CharArray(nameLen) { i -> (dir[p + 46 + i].toInt() and 0xFF).toChar() }.concatToString()
            p += 46 + nameLen + extraLen + commentLen
        }
        return out
    }

    private fun u16(b: ByteArray, o: Int): Int = (b[o].toInt() and 0xFF) or ((b[o + 1].toInt() and 0xFF) shl 8)
    private fun u32(b: ByteArray, o: Int): Long = u16(b, o).toLong() or (u16(b, o + 2).toLong() shl 16)
    private fun u64(b: ByteArray, o: Int): Long = u32(b, o) or (u32(b, o + 4) shl 32)
}
