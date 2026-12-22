// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/**
 * What a background worker does after one [UploadManager.drain]: pure, so the rule is tested without WorkManager.
 * The queue has its own backoff (`notBeforeMs`); the platform only needs to know WHEN to come back.
 */
sealed interface WorkNext {
    /** Nothing left that a worker can move (all done, or the rest waits for a person). */
    data object Finished : WorkNext
    /** Wait here, then drain again: the next job is due soon. */
    data class WaitHere(val ms: Long) : WorkNext
    /** Leave and be woken after [ms] (a long backoff must not hold a worker slot). */
    data class WakeLater(val ms: Long) : WorkNext
}

object UploadWorkPlan {
    /** A wait up to this long stays in the running worker. */
    const val STAY_MS = 30_000L

    /** What a worker should look at to tell whether a round changed anything. */
    fun snapshot(jobs: List<UploadJob>): List<String> =
        jobs.filter { it.active }.map { "${it.localId}|${it.state}|${it.offset}|${it.attempts}|${it.notBeforeMs}|${it.blocked}" }.sorted()

    /**
     * [wakeMs] is what [UploadManager.drain] returned. A job in backoff gives a wake time; no wake time with runnable jobs left means the
     * round was cut at its limit (go again) unless nothing changed since [before] (a job that cannot run for a reason the queue does not
     * date, such as one waiting behind a blocked job: stop, the person fixes it).
     */
    fun after(before: List<UploadJob>, now: List<UploadJob>, wakeMs: Long?, nowMs: Long): WorkNext {
        // a round runs at most 8 jobs: when others can run NOW (and the last round changed something), go again before any wait
        if (snapshot(before) != snapshot(now) && UploadQueue(now).runnable(nowMs, RunConditions(online = true), 1).isNotEmpty()) return WorkNext.WaitHere(0)
        if (wakeMs != null) {
            val d = (wakeMs - nowMs).coerceAtLeast(0)
            return if (d <= STAY_MS) WorkNext.WaitHere(d) else WorkNext.WakeLater(d)
        }
        val pending = now.any { it.active && it.state != UploadState.BLOCKED }
        if (!pending) return WorkNext.Finished
        return if (snapshot(before) == snapshot(now)) WorkNext.Finished else WorkNext.WaitHere(0)
    }
}
