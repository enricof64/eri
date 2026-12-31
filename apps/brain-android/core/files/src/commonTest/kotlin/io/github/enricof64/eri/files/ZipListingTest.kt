// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** The archive listing, on zip bytes built here (invented names, no data in the entries: only the directory is read). */
class ZipListingTest {
    private fun le(v: Long, n: Int) = ByteArray(n) { ((v shr (8 * it)) and 0xFF).toByte() }

    private fun central(name: String, utf8: Boolean = true): ByteArray {
        val n = name.encodeToByteArray()
        return le(0x02014b50, 4) + ByteArray(4) + le(if (utf8) 0x800 else 0, 2) + ByteArray(18) + le(n.size.toLong(), 2) + ByteArray(16) + n
    }

    private fun zip(names: List<String>, comment: String = ""): ByteArray {
        val dir = names.fold(ByteArray(0)) { a, n -> a + central(n) }
        val c = comment.encodeToByteArray()
        val body = ByteArray(10) { 7 } // pretend entry data in front of the directory
        val eocd = le(0x06054b50, 4) + ByteArray(4) + le(names.size.toLong(), 2) + le(names.size.toLong(), 2) +
            le(dir.size.toLong(), 4) + le(body.size.toLong(), 4) + le(c.size.toLong(), 2) + c
        return body + dir + eocd
    }

    private fun list(b: ByteArray) = ZipListing.names(b.size.toLong()) { off, len ->
        if (off >= b.size) ByteArray(0) else b.copyOfRange(off.toInt(), minOf(b.size.toLong(), off + len).toInt())
    }

    @Test fun listsNamesInOrder() = assertEquals(listOf("notes/a.txt", "notes/b.txt", "Café.txt"), list(zip(listOf("notes/a.txt", "notes/b.txt", "Café.txt"))))

    @Test fun emptyArchiveIsAnEmptyList() = assertEquals(emptyList(), list(zip(emptyList())))

    @Test fun findsTheEndRecordBehindAComment() = assertEquals(listOf("a.txt"), list(zip(listOf("a.txt"), comment = "made for the garden club")))

    @Test fun notAZipIsNull() {
        assertNull(list("this is not an archive at all, just text".encodeToByteArray()))
        assertNull(list(byteArrayOf(0x1f, 0x8b.toByte(), 8, 0, 0, 0, 0, 0, 0, 3) + ByteArray(40)))
        assertNull(list(ByteArray(3)))
    }

    @Test fun aDirectoryPastTheFileIsRefused() {
        val b = zip(listOf("a.txt"))
        b[b.size - 6] = 0x7f // directory offset field low byte: points far past the end
        assertNull(list(b))
    }

    @Test fun stopsAtTheCap() {
        val names = (1..ZipListing.MAX_NAMES + 50).map { "f$it.txt" }
        assertEquals(ZipListing.MAX_NAMES, list(zip(names))!!.size)
    }
}
