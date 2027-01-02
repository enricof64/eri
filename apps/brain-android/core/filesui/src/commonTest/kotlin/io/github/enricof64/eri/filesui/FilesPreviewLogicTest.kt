// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.UploadJob
import io.github.enricof64.eri.files.UploadRequest
import io.github.enricof64.eri.files.UploadState
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The preview header ("3 of 12") and the single upload indicator, as plain logic. */
class FilesPreviewLogicTest {
    @Test fun positionIsOneBasedAndOnlyShownForAGroup() {
        assertEquals(3 to 12, PreviewPosition.of(2, 12))
        assertEquals(1 to 2, PreviewPosition.of(0, 2))
        assertNull(PreviewPosition.of(0, 1))
        assertNull(PreviewPosition.of(0, 0))
        assertNull(PreviewPosition.of(5, 3))
        assertNull(PreviewPosition.of(-1, 3))
    }

    private fun job(id: String, state: UploadState, size: Long = 100, offset: Long = 0) =
        UploadJob(id, "alice", UploadRequest("0190c0de-0000-4000-8000-" + id.padStart(12, '0'), "Notes/$id.bin", size), "src-$id", 1, state, offset = offset)

    @Test fun manyUploadsFoldIntoOneIndicator() {
        val s = UploadSummary.of(listOf(job("1", UploadState.UPLOADING, 100, 50), job("2", UploadState.QUEUED, 100), job("3", UploadState.UPLOADING, 200, 50)))
        assertEquals(3, s.inFlight)
        assertTrue(s.sending)
        assertEquals(25, s.percent) // (50 + 0 + 50) of 400 bytes
        assertTrue(s.blocked.isEmpty())
    }

    @Test fun aBlockedJobKeepsItsOwnRowAndIsNotCounted() {
        val s = UploadSummary.of(listOf(job("1", UploadState.UPLOADING, 100, 10), job("2", UploadState.BLOCKED)))
        assertEquals(1, s.inFlight)
        assertEquals(listOf("2"), s.blocked.map { it.localId })
    }

    @Test fun finishedJobsAreIgnoredAndNothingMeansEmpty() {
        assertTrue(UploadSummary.of(emptyList()).isEmpty)
        assertTrue(UploadSummary.of(listOf(job("1", UploadState.DONE), job("2", UploadState.CANCELLED))).isEmpty)
    }

    @Test fun confirmingOnlyWhenEveryJobAwaitsTheServer() {
        assertTrue(UploadSummary.of(listOf(job("1", UploadState.COMMITTING, 10, 10), job("2", UploadState.CHECKING, 10, 10))).confirming)
        assertEquals(false, UploadSummary.of(listOf(job("1", UploadState.COMMITTING, 10, 10), job("2", UploadState.QUEUED))).confirming)
    }

    @Test fun queuedAndNotMovingIsWaiting() {
        assertTrue(UploadSummary.of(listOf(job("1", UploadState.QUEUED))).onlyWaiting)
        assertTrue(!UploadSummary.of(listOf(job("1", UploadState.UPLOADING, 100, 5), job("2", UploadState.QUEUED))).onlyWaiting)
        assertTrue(!UploadSummary.of(listOf(job("1", UploadState.BLOCKED))).onlyWaiting)
        assertTrue(!UploadSummary.of(emptyList()).onlyWaiting)
    }

    @Test fun folderSubtitleIsTheParentNeverTheNameItself() {
        assertNull(FolderSubtitle.of(""))
        assertNull(FolderSubtitle.of("Many"))
        assertEquals("Projects", FolderSubtitle.of("Projects/Many"))
        assertEquals("Projects/2027", FolderSubtitle.of("Projects/2027/Many"))
    }
}
