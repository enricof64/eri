// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.FileKind
import io.github.enricof64.eri.messaggi.ui.fileKindFor
import io.github.enricof64.eri.messaggi.ui.formatDuration
import io.github.enricof64.eri.messaggi.ui.humanReadableFileSize
import io.github.enricof64.eri.messaggi.ui.parseGeoCoordinates
import io.github.enricof64.eri.messaggi.ui.staticMapUrl
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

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

    // ── [formatDuration] — `internal`, not `private`, specifically so [ConversationScreen] can
    // reuse it for both the live recording timer (feature request, Part A, counting UP) and the
    // voice-note review step's own duration label (Part B), one mm:ss formatter for the whole
    // module. ──

    @Test fun zeroMillisIsZeroZero() {
        assertEquals("0:00", formatDuration(0L))
    }

    @Test fun wholeSecondsUnderAMinute() {
        assertEquals("0:07", formatDuration(7_000L))
    }

    @Test fun secondsPadToTwoDigits() {
        assertEquals("0:05", formatDuration(5_000L))
    }

    @Test fun exactlyOneMinuteRollsOverCleanly() {
        assertEquals("1:00", formatDuration(60_000L))
    }

    @Test fun minutesAndSecondsTogether() {
        assertEquals("2:34", formatDuration(154_000L))
    }

    @Test fun partialSecondsTruncateRatherThanRound() {
        // 1_999ms is "almost 2s" but must read as 1s, not round up — same truncating convention
        // every other duration display in this app already follows.
        assertEquals("0:01", formatDuration(1_999L))
    }

    @Test fun negativeMillisAreCoercedToZeroRatherThanGoingNegative() {
        assertEquals("0:00", formatDuration(-500L))
    }

    // ── [parseGeoCoordinates]/[staticMapUrl] (2026-11-11 map-thumbnail feature): pure and unit-
    // tested on purpose, same convention as [fileKindFor]/[humanReadableFileSize] above. ──

    @Test fun parsesAPlainGeoUri() {
        assertEquals(10.12345 to 20.67890, parseGeoCoordinates("geo:10.12345,20.67890"))
    }

    @Test fun ignoresAnAccuracyParameter() {
        assertEquals(10.12345 to 20.67890, parseGeoCoordinates("geo:10.12345,20.67890;u=35"))
    }

    @Test fun ignoresAQuerySuffix() {
        // The same shape [openDeviceMapsApp] itself appends (`?q=lat,lon`) — this app never
        // feeds its own URI back into this parser today, but a future caller might.
        assertEquals(10.12345 to 20.67890, parseGeoCoordinates("geo:10.12345,20.67890?q=10.12345,20.67890"))
    }

    @Test fun ignoresAThirdAltitudeComponent() {
        assertEquals(10.12345 to 20.67890, parseGeoCoordinates("geo:10.12345,20.67890,120"))
    }

    @Test fun nonNumericCoordinatesAreNull() {
        assertNull(parseGeoCoordinates("geo:not-a-number,20.67890"))
    }

    @Test fun missingSecondCoordinateIsNull() {
        assertNull(parseGeoCoordinates("geo:10.12345"))
    }

    @Test fun outOfRangeLatitudeIsNull() {
        assertNull(parseGeoCoordinates("geo:200.0,20.67890"))
    }

    @Test fun outOfRangeLongitudeIsNull() {
        assertNull(parseGeoCoordinates("geo:10.12345,200.0"))
    }

    @Test fun staticMapUrlCentersAndSizesOnTheCoordinate() {
        val url = staticMapUrl(10.12345, 20.67890) // invented coordinates, not a real place — privacy-guard: allow
        assertTrue(url.startsWith("https://staticmap.maptoolkit.net/?"))
        assertTrue(url.contains("center=10.12345,20.67890"), url) // privacy-guard: allow
        assertTrue(url.contains("size=480x240"), url)
    }
}
