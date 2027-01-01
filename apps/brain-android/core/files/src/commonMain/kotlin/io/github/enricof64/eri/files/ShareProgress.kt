// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/** The steps a file sent from another app goes through, in order. [FAILED] is the one that needs a person. */
enum class SharePhase { RECEIVED, QUEUED, SENDING, DONE, FAILED }

/**
 * Follows the upload jobs made for the files of one "Send to ERI Files", for the status screen. The queue forgets a job once it is done
 * (the worker tidies it away), so "no longer in the queue" after having been seen is read as uploaded, never as lost; a job last seen
 * cancelled stays cancelled. Immutable: [advance] returns the next picture for the jobs the queue holds now.
 */
class ShareTrack private constructor(private val seen: Map<String, UploadJob>, private val vanished: Set<String>) {
    constructor(jobs: List<UploadJob>) : this(jobs.associateBy { it.localId }, emptySet())

    val total: Int get() = seen.size

    fun advance(current: List<UploadJob>): ShareTrack {
        val now = current.associateBy { it.localId }
        val nextSeen = seen.mapValues { (id, old) -> now[id] ?: old }
        val gone = seen.keys.filter { it !in now }.toSet() + vanished
        return ShareTrack(nextSeen, gone)
    }

    private fun phaseOf(id: String, j: UploadJob): SharePhase = when {
        id in vanished -> if (j.state == UploadState.CANCELLED || j.state == UploadState.BLOCKED) SharePhase.FAILED else SharePhase.DONE
        j.state == UploadState.DONE -> SharePhase.DONE
        j.state == UploadState.BLOCKED || j.state == UploadState.CANCELLED -> SharePhase.FAILED
        j.state == UploadState.QUEUED -> SharePhase.QUEUED
        else -> SharePhase.SENDING
    }

    /** The step of the whole send: the earliest step any file is still at; FAILED as soon as one needs a person. */
    val phase: SharePhase get() {
        if (seen.isEmpty()) return SharePhase.RECEIVED
        val all = seen.map { (id, j) -> phaseOf(id, j) }
        return if (SharePhase.FAILED in all) SharePhase.FAILED else all.minBy { it.ordinal }
    }

    /** The last attempt of a file that is still to go failed for lack of network: the screen says it waits for the network (same test as the Add flow). */
    val waitingForNetwork: Boolean get() = seen.any { (id, j) -> phaseOf(id, j).let { it == SharePhase.QUEUED || it == SharePhase.SENDING } && j.lastError?.endsWith("network") == true }

    /**
     * The code of a problem that is being retried by itself (a full server, a full space): the file is still on its way, but the screen says why it is not moving.
     * Network is not one of them (it has its own line), and a stopped file is [failed], not this.
     */
    val retrying: String? get() = seen.entries.firstNotNullOfOrNull { (id, j) ->
        j.lastError?.takeIf { phaseOf(id, j).let { p -> p == SharePhase.QUEUED || p == SharePhase.SENDING } && !it.endsWith("network") }
    }

    /** Files that are through / that stopped. */
    val doneCount: Int get() = seen.count { (id, j) -> phaseOf(id, j) == SharePhase.DONE }
    val failed: List<UploadJob> get() = seen.filter { (id, j) -> phaseOf(id, j) == SharePhase.FAILED }.values.toList()

    /** 0..100 over every file's bytes; a done file counts as whole. */
    val percent: Int get() {
        val size = seen.values.sumOf { it.request.size.coerceAtLeast(0) }
        if (size <= 0) return if (phase == SharePhase.DONE) 100 else 0
        val done = seen.map { (id, j) -> if (phaseOf(id, j) == SharePhase.DONE) j.request.size.coerceAtLeast(0) else j.offset.coerceIn(0, j.request.size.coerceAtLeast(0)) }.sum()
        return ((done * 100) / size).toInt().coerceIn(0, 100)
    }

    /** The job ids still followed (for retry). */
    val ids: List<String> get() = seen.keys.toList()
}

/** A destination kept between two sends ("last destination"): four fields in one string, no JSON needed. */
object DestinationCodec {
    private const val SEP = '\u0001'

    fun encode(d: Destination): String = listOf(d.space, d.id.orEmpty(), d.path, d.title).joinToString(SEP.toString())

    fun decode(text: String?): Destination? {
        val p = text?.split(SEP) ?: return null
        if (p.size != 4 || p[0].isEmpty()) return null
        return Destination(p[0], p[1].ifEmpty { null }, p[2], p[3])
    }
}
