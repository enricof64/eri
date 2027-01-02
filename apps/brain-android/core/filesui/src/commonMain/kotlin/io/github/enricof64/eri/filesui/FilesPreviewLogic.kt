// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.UploadJob
import io.github.enricof64.eri.files.UploadState

/** Where the open file stands among the files the person can swipe through ("3 of 12"). */
internal object PreviewPosition {
    /** 1-based position and total, or null when there is nothing to say (a single file, or an index outside the group). */
    fun of(index: Int, total: Int): Pair<Int, Int>? = if (total > 1 && index in 0 until total) (index + 1) to total else null
}

/**
 * The uploads of a folder folded into ONE indicator: how many files are on their way, how far along they are together, and which
 * jobs wait for a person. A queue of five files is one chip with one bar, not five stacked rows.
 */
internal data class UploadSummary(
    /** Jobs that are moving or queued (not blocked). */
    val inFlight: Int,
    /** True when at least one of them is sending bytes now. */
    val sending: Boolean,
    /** True when every one of them is only waiting for the server to confirm. */
    val confirming: Boolean,
    /** Overall progress of the in-flight jobs, 0..100. */
    val percent: Int,
    /** Blocked jobs: each keeps its own row because only a person can settle it (retry or dismiss). */
    val blocked: List<UploadJob>,
) {
    val isEmpty: Boolean get() = inFlight == 0 && blocked.isEmpty()

    /** Files are queued and nothing is moving: with no network this is what "waiting" means. */
    val onlyWaiting: Boolean get() = inFlight > 0 && !sending && !confirming

    companion object {
        fun of(jobs: List<UploadJob>): UploadSummary {
            val live = jobs.filter { !it.terminal && it.state != UploadState.BLOCKED }
            val total = live.sumOf { it.request.size.coerceAtLeast(0) }
            val done = live.sumOf { it.offset.coerceIn(0, it.request.size.coerceAtLeast(0)) }
            val pct = if (total <= 0) 0 else ((done * 100) / total).toInt().coerceIn(0, 100)
            return UploadSummary(
                inFlight = live.size,
                sending = live.any { it.state == UploadState.UPLOADING },
                confirming = live.isNotEmpty() && live.all { it.state == UploadState.COMMITTING || it.state == UploadState.CHECKING },
                percent = pct,
                blocked = jobs.filter { it.state == UploadState.BLOCKED },
            )
        }
    }
}

/** The small line under a folder's name: the folder it sits in, or nothing (never the name again). */
internal object FolderSubtitle {
    fun of(path: String): String? = io.github.enricof64.eri.files.FilePath.parent(path).ifEmpty { null }
}
