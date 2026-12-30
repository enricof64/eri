// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import io.github.enricof64.eri.files.BlockReason
import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Crumb
import io.github.enricof64.eri.files.FilesAction
import io.github.enricof64.eri.files.SharedFolder
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.SpaceRole
import io.github.enricof64.eri.files.UploadJob
import io.github.enricof64.eri.files.UploadRequest
import io.github.enricof64.eri.files.UploadState
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class ErifWriteTest {
    private fun job(id: String, state: UploadState, size: Long = 100, offset: Long = 0, at: Long = 1, blocked: BlockReason? = null) =
        UploadJob(id, "alice", UploadRequest(opId = id, path = "a/$id.txt", size = size, createOnly = true), "file:/x", at, state = state, offset = offset, blocked = blocked)

    @Test fun aSharedFolderIsReadOnlyWhateverTheSpaceSays() {
        val shared = Crumb("alice", "f1", "", "Plans", shared = SharedFolder("alice", "f1", "Plans", role = "write"))
        assertEquals(SpaceRole.READ, ErifWrite.roleAt(shared, emptyList()))
        assertFalse(ErifWrite.may(FilesAction.UPLOAD, Capabilities.NATIVE, ErifWrite.roleAt(shared, emptyList())))
    }

    @Test fun noCrumbOrUnknownSpaceIsReadOnly() {
        assertEquals(SpaceRole.READ, ErifWrite.roleAt(null, emptyList()))
        assertEquals(SpaceRole.READ, ErifWrite.roleAt(Crumb("nowhere", null, "", "x"), emptyList()))
    }

    @Test fun theBackendWithoutWriteNeverOffersUpload() {
        assertFalse(ErifWrite.may(FilesAction.UPLOAD, Capabilities.NONE, SpaceRole.OWNER))
        assertTrue(ErifWrite.may(FilesAction.UPLOAD, Capabilities.NATIVE, SpaceRole.WRITE))
        assertFalse(ErifWrite.may(FilesAction.UPLOAD, Capabilities.NATIVE, SpaceRole.READ))
    }

    @Test fun stateToStatus() {
        assertEquals(ErifWrite.Status.WAITING, ErifWrite.status(job("a", UploadState.QUEUED)))
        assertEquals(ErifWrite.Status.RUNNING, ErifWrite.status(job("a", UploadState.UPLOADING)))
        assertEquals(ErifWrite.Status.CHECKING, ErifWrite.status(job("a", UploadState.CHECKING)))
        assertEquals(ErifWrite.Status.FAILED, ErifWrite.status(job("a", UploadState.BLOCKED)))
        assertEquals(ErifWrite.Status.DONE, ErifWrite.status(job("a", UploadState.DONE)))
    }

    @Test fun progressIsClampedAndDoneIsFull() {
        assertEquals(0.5f, ErifWrite.progress(job("a", UploadState.UPLOADING, size = 100, offset = 50)))
        assertEquals(1f, ErifWrite.progress(job("a", UploadState.UPLOADING, size = 100, offset = 900)))
        assertEquals(1f, ErifWrite.progress(job("a", UploadState.DONE, size = 100, offset = 0)))
        assertEquals(0f, ErifWrite.progress(job("a", UploadState.UPLOADING, size = 0, offset = 0)))
    }

    @Test fun retryOnlyForAPersonsProblemAndNeverForABug() {
        assertTrue(ErifWrite.canRetry(job("a", UploadState.BLOCKED, blocked = BlockReason.QUOTA)))
        assertFalse(ErifWrite.canRetry(job("a", UploadState.BLOCKED, blocked = BlockReason.INTERNAL)))
        assertFalse(ErifWrite.canRetry(job("a", UploadState.UPLOADING)))
    }

    @Test fun aJobInDoubtCannotBeDismissed() {
        assertFalse(ErifWrite.canDismiss(job("a", UploadState.COMMITTING)))
        assertFalse(ErifWrite.canDismiss(job("a", UploadState.CHECKING)))
        assertTrue(ErifWrite.canDismiss(job("a", UploadState.BLOCKED)))
    }

    @Test fun unfinishedFirstThenNewestFirst() {
        val l = listOf(job("done", UploadState.DONE, at = 9), job("old", UploadState.QUEUED, at = 1), job("new", UploadState.UPLOADING, at = 5))
        assertEquals(listOf("new", "old", "done"), ErifWrite.order(l).map { it.localId })
        assertEquals(2, ErifWrite.open(l))
    }

    @Test fun reasonsAreFewKinds() {
        assertEquals(ErifWrite.Why.CONFLICT, ErifWrite.why(BlockReason.NAME_COLLISION))
        assertEquals(ErifWrite.Why.QUOTA, ErifWrite.why(BlockReason.QUOTA))
        assertEquals(ErifWrite.Why.OTHER, ErifWrite.why(null))
    }
}
