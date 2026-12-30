// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.ops

import io.github.enricof64.eri.archive.ops.IncomingScan.Kind
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class IncomingScanTest {
    private fun bytes(vararg b: Int) = ByteArray(b.size) { b[it].toByte() }

    @Test fun theBytesWinOverTheName() {
        assertEquals(Kind.PROGRAM, IncomingScan.kind("holiday.pdf", bytes(0x7F, 0x45, 0x4C, 0x46, 2, 1)))
        assertEquals(Kind.PROGRAM, IncomingScan.kind("invoice.docx", bytes(0x4D, 0x5A, 0x90, 0)))
        assertEquals(Kind.SCRIPT, IncomingScan.kind("readme.txt", "#!/bin/sh\necho".toByteArray()))
        assertEquals(Kind.PROGRAM, IncomingScan.kind("a.bin", "dex\n035".toByteArray()))
    }

    @Test fun aDangerousNameIsDangerousWhateverTheBytes() {
        assertEquals(Kind.ANDROID_PACKAGE, IncomingScan.kind("app-release.APK", bytes(0x50, 0x4B, 3, 4)))
        assertEquals(Kind.ANDROID_PACKAGE, IncomingScan.kind("bundle.xapk", ByteArray(0)))
        assertEquals(Kind.SCRIPT, IncomingScan.kind("setup.bat", "echo".toByteArray()))
        assertEquals(Kind.SCRIPT, IncomingScan.kind("run.SH", ByteArray(0)))
    }

    @Test fun ordinaryFilesAreOpenable() {
        assertTrue(IncomingScan.mayOpen("report.pdf", "%PDF-1.7".toByteArray()))
        assertTrue(IncomingScan.mayOpen("photo.jpg", bytes(0xFF, 0xD8, 0xFF)))
        assertTrue(IncomingScan.mayOpen("archive.zip", bytes(0x50, 0x4B, 3, 4)))
        assertTrue(IncomingScan.mayOpen("empty", ByteArray(0)))
    }

    @Test fun programsAndScriptsAreNeverOpenedButNotRefusedForUpload() {
        assertFalse(IncomingScan.mayOpen("x.apk", ByteArray(0)))
        assertEquals(IncomingScan.Verdict.Careful(Kind.SCRIPT), IncomingScan.check("x.sh", 10, ByteArray(0)))
        assertEquals(IncomingScan.Verdict.Ok, IncomingScan.check("x.pdf", 10, ByteArray(0)))
    }

    @Test fun theSizeLimitIsAboveEverything() {
        assertEquals(IncomingScan.Verdict.TooLarge, IncomingScan.check("big.mkv", IncomingScan.MAX_BYTES + 1, ByteArray(0)))
        assertEquals(IncomingScan.Verdict.Ok, IncomingScan.check("big.mkv", IncomingScan.MAX_BYTES, ByteArray(0)))
    }
}
