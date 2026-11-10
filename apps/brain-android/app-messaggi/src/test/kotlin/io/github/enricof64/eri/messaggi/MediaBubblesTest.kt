package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.FileKind
import io.github.enricof64.eri.messaggi.ui.fileKindFor
import io.github.enricof64.eri.messaggi.ui.humanReadableFileSize
import kotlin.test.Test
import kotlin.test.assertEquals

/**
 * [fileKindFor] (restyle stage 3, Part B point 2: the file bubble's icon) and
 * [humanReadableFileSize] — both plain/pure (no `android.*`/Compose [androidx.compose.ui.graphics.
 * vector.ImageVector] in the signature), unlike the icon lookup itself, which this module's
 * Robolectric-free unit tests cannot safely exercise (see WaveformExtractorTest's own doc on the
 * same limitation).
 */
class MediaBubblesTest {
    @Test fun pdfByMimetype() {
        assertEquals(FileKind.PDF, fileKindFor("application/pdf", "whatever"))
    }

    @Test fun pdfByExtensionWhenMimetypeIsMissing() {
        assertEquals(FileKind.PDF, fileKindFor(null, "contratto.PDF"))
    }

    @Test fun spreadsheetByExtension() {
        assertEquals(FileKind.SPREADSHEET, fileKindFor("application/octet-stream", "conti.xlsx"))
    }

    @Test fun documentByExtension() {
        assertEquals(FileKind.DOCUMENT, fileKindFor(null, "lettera.docx"))
    }

    @Test fun archiveByExtension() {
        assertEquals(FileKind.ARCHIVE, fileKindFor(null, "backup.zip"))
    }

    @Test fun mimetypeWinsOverAMisleadingExtension() {
        // A bridge-declared mimetype is trusted first (see the function's own doc) — an
        // extension-less or mismatched name never overrides a real `info.mimetype`.
        assertEquals(FileKind.PDF, fileKindFor("application/pdf", "scan_no_extension"))
    }

    @Test fun unknownFallsBackToGeneric() {
        assertEquals(FileKind.GENERIC, fileKindFor("application/octet-stream", "mystery.bin"))
    }

    @Test fun byteSizesStayInBytes() {
        assertEquals("512 B", humanReadableFileSize(512L))
    }

    @Test fun kilobyteSizesRoundToWholeKb() {
        assertEquals("4 KB", humanReadableFileSize(4_000L))
    }

    @Test fun megabyteSizesKeepOneDecimal() {
        assertEquals("2.5 MB", humanReadableFileSize(2_500_000L))
    }

    @Test fun unknownSizeIsBlankNotAGuess() {
        assertEquals("", humanReadableFileSize(null))
        assertEquals("", humanReadableFileSize(-1L))
    }
}
