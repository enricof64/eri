// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.AttachmentTooLargeException
import io.github.enricof64.eri.chat.code.readCapped
import java.io.InputStream
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

/** ERI Code attachments are read with a cap, never whole (report-2 #6). */
class AttachmentReadTest {
    /** An endless stream that counts what was read from it. */
    private class Endless : InputStream() {
        var read = 0L
        override fun read(): Int { read++; return 'x'.code }
        override fun read(b: ByteArray, off: Int, len: Int): Int { b.fill('x'.code.toByte(), off, off + len); read += len; return len }
    }

    @Test fun aFileWithinTheCapIsReadWhole() {
        val data = ByteArray(1000) { it.toByte() }
        assertContentEquals(data, readCapped(data.inputStream(), 1000))
    }

    @Test fun aHugeFileStopsOneByteAfterTheCap() {
        val s = Endless()
        assertFailsWith<AttachmentTooLargeException> { readCapped(s, 100_000) }
        assertTrue(s.read <= 100_001, "read ${s.read} bytes")
    }
}
