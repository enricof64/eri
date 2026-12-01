// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.sanitizeFilename
import kotlin.test.Test
import kotlin.test.assertEquals

/**
 * [sanitizeFilename] (restyle stage 3, Part B point 2: file bubble "tap to open") — the remote
 * `content.body`/`content.filename` of an `m.file` event is attacker-controlled (any contact can
 * send any string there), so this is checked in isolation from [io.github.enricof64.eri.messaggi.
 * data.FileOpening.openFileIntent] itself, which needs a real [android.content.Context]/
 * `FileProvider` this module's Robolectric-free unit tests cannot exercise (see the README).
 */
class FileOpeningTest {
    @Test fun plainFilenamePassesThrough() {
        assertEquals("report.pdf", sanitizeFilename("report.pdf"))
    }

    @Test fun stripsADirectoryComponent() {
        assertEquals("passwd", sanitizeFilename("/etc/passwd"))
        assertEquals("passwd", sanitizeFilename("../../../etc/passwd"))
    }

    @Test fun stripsAWindowsStyleDirectoryComponent() {
        assertEquals("evil.exe", sanitizeFilename("C:\\Windows\\System32\\evil.exe"))
    }

    @Test fun neutralizesTraversalSequencesLeftInTheBareName() {
        // "...." is two non-overlapping ".." pairs -> two underscores, not a guess at how many
        // dots were there.
        assertEquals("__passwd", sanitizeFilename("....passwd"))
    }

    @Test fun blankOrEmptyNameFallsBackToAGenericOne() {
        assertEquals("file", sanitizeFilename(""))
        assertEquals("file", sanitizeFilename("   "))
        assertEquals("file", sanitizeFilename("/"))
    }
}
