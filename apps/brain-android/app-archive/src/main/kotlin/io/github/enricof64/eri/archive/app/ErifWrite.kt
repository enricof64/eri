// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import io.github.enricof64.eri.files.BlockReason
import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Crumb
import io.github.enricof64.eri.files.FilesAction
import io.github.enricof64.eri.files.FilesGate
import io.github.enricof64.eri.files.SharedFolders
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.SpaceRole
import io.github.enricof64.eri.files.UploadJob
import io.github.enricof64.eri.files.UploadState

/**
 * The pure rules of the write side of the ERI Files place (spec 1000, slice A2b): who may write where, and how an upload is told in a
 * few plain words. The queue itself is `UploadManager` of `:core:files` (resumable, restart safe); nothing of it is repeated here.
 */
object ErifWrite {
    /**
     * The role the person has at [crumb]. Inside a folder that someone else shared the app only reads (how one granted folder is
     * addressed for a write is not documented yet, so it is never guessed); elsewhere the role of the space as the server states it.
     */
    fun roleAt(crumb: Crumb?, spaces: List<Space>): SpaceRole {
        if (crumb == null) return SpaceRole.READ
        if (crumb.shared != null) return SharedFolders.ROLE_IN_APP
        return spaces.firstOrNull { it.name == crumb.space }?.let { FilesGate.roleOf(it) } ?: SpaceRole.READ
    }

    /** The one gate: the backend has the capability AND the role is high enough. A button is shown only when this is true. */
    fun may(action: FilesAction, caps: Capabilities, role: SpaceRole): Boolean = FilesGate.allowed(action, caps, role)

    /** What a row of the transfer list says. One word each; the screen turns it into a sentence and shows the reason next to it. */
    enum class Status { WAITING, RUNNING, CHECKING, DONE, STOPPED, FAILED }

    fun status(j: UploadJob): Status = when (j.state) {
        UploadState.QUEUED -> Status.WAITING
        UploadState.OPENING, UploadState.UPLOADING, UploadState.COMMITTING -> Status.RUNNING
        UploadState.CHECKING -> Status.CHECKING
        UploadState.DONE -> Status.DONE
        UploadState.CANCELLED -> Status.STOPPED
        UploadState.BLOCKED -> Status.FAILED
    }

    /** The reasons a person can act on, in a few kinds (a screen turns each into one short sentence with what to do). */
    enum class Why { CONFLICT, NAME, QUOTA, TOO_LARGE, SIGN_IN, DENIED, EXPIRED, GAVE_UP, OTHER }

    fun why(r: BlockReason?): Why = when (r) {
        BlockReason.CONFLICT, BlockReason.NAME_COLLISION -> Why.CONFLICT
        BlockReason.INVALID_NAME -> Why.NAME
        BlockReason.QUOTA -> Why.QUOTA
        BlockReason.TOO_LARGE -> Why.TOO_LARGE
        BlockReason.AUTH -> Why.SIGN_IN
        BlockReason.FORBIDDEN -> Why.DENIED
        BlockReason.OP_EXPIRED -> Why.EXPIRED
        BlockReason.GAVE_UP -> Why.GAVE_UP
        else -> Why.OTHER
    }

    /** 0..1 of the bytes the server is known to hold; a finished job is 1. A job whose size is zero has nothing to count. */
    fun progress(j: UploadJob): Float = when {
        j.state == UploadState.DONE -> 1f
        j.request.size <= 0 -> 0f
        else -> (j.offset.toDouble() / j.request.size).toFloat().coerceIn(0f, 1f)
    }

    /** Whether "Try again" is offered: only a job that stopped for a person, never one still in doubt about the server. */
    fun canRetry(j: UploadJob): Boolean = j.state == UploadState.BLOCKED && j.blocked != BlockReason.INTERNAL && j.blocked != BlockReason.UNSUPPORTED

    /** Whether the row can be removed from the list: over, or stopped for a person (a job in doubt stays until the server answers). */
    fun canDismiss(j: UploadJob): Boolean = j.state != UploadState.COMMITTING && j.state != UploadState.CHECKING

    /** The list shows the unfinished first, then the finished, so a problem is never under a screen of green rows. */
    fun order(jobs: List<UploadJob>): List<UploadJob> = jobs.sortedWith(compareBy<UploadJob> { it.terminal }.thenByDescending { it.enqueuedAtMs })

    /** How many jobs still need to run (shown on the home card). A blocked job counts: it waits for the person. */
    fun open(jobs: List<UploadJob>): Int = jobs.count { it.active }
    fun blocked(jobs: List<UploadJob>): Int = jobs.count { it.state == UploadState.BLOCKED }
}
