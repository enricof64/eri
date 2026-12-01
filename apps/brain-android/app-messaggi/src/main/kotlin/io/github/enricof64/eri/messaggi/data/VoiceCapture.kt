// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import io.github.enricof64.eri.messaggi.ui.StagedVoiceNote
import java.io.File
import java.net.URLEncoder
import java.util.Properties
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** The slice of [VoiceRecorder] that [VoiceCaptureSession] drives; a fake stands in for it in the
 * JVM tests (a real one needs a microphone). One instance records ONE segment. */
interface SegmentRecorder {
    fun start(): Boolean
    fun pause(): Boolean
    fun resume(): Boolean
    fun elapsedActiveMillis(): Long
    /** The file of the open segment (for crash checkpoints), or `null` when none is open. */
    fun currentFile(): File?
    fun currentAmplitude(): Int
    /** Finishes the segment: the finished file and its active duration, or `null` (too short, or
     * nothing usable on disk). */
    fun stopAndFinish(): Pair<File, Long>?
    /** Throws the segment away. */
    fun cancel(): Boolean
}

/** `IDLE`: nothing is being captured. `RECORDING`: the microphone is live. `PAUSED`: the owner paused
 * with the pause button (the segment is still open, resumable in place). An INTERRUPTION (focus
 * lost, call, headset change, recorder error, ...) is not a phase: it closes the segment, keeps
 * the audio as a draft flagged `interrupted` and returns to `IDLE` (see [VoiceCaptureSession]). */
enum class VoiceCapturePhase { IDLE, RECORDING, PAUSED }

data class VoiceCaptureState(val phase: VoiceCapturePhase = VoiceCapturePhase.IDLE, val roomId: String? = null)

/** Whether the screen must stay on: from the first moment of a recording until the note was sent or
 * thrown away, so while capturing (also paused) here, and while the finished/interrupted draft
 * is still on screen waiting for the decision. */
fun keepScreenOnFor(capturingHere: Boolean, hasStagedNote: Boolean): Boolean = capturingHere || hasStagedNote

/**
 * Where an unsent voice note lives so that it survives the screen being destroyed, the process
 * being killed and the app being reopened: one small properties file per conversation next to the
 * audio file, both in [dir] (app-private storage, NOT the OS cache). Plain `java.io`, unit-tested.
 * Nothing here ever deletes audio on its own: only [clear] with `deleteFile`, called after the
 * person sent or discarded the note.
 */
class VoiceDraftStore(private val dir: File) {
    /** A segment that was still being recorded when the last checkpoint was taken. */
    data class Live(val file: File, val durationMillis: Long)

    private fun propsFile(roomId: String) = File(dir, "draft-" + URLEncoder.encode(roomId, "UTF-8") + ".properties")

    private fun read(roomId: String): Properties? {
        val f = propsFile(roomId)
        if (!f.isFile) return null
        return runCatching { Properties().also { p -> f.inputStream().use { p.load(it) } } }.getOrNull()
    }

    private fun write(roomId: String, p: Properties) {
        dir.mkdirs()
        val f = propsFile(roomId)
        val tmp = File(dir, f.name + ".tmp")
        tmp.outputStream().use { p.store(it, null) }
        if (!tmp.renameTo(f)) { f.delete(); tmp.renameTo(f) }
    }

    /** Records [note] as the pending draft of [roomId] (clears any live checkpoint). */
    fun save(roomId: String, note: StagedVoiceNote) {
        val p = Properties()
        p.setProperty("file", note.file.name)
        p.setProperty("durationMillis", note.durationMillis.toString())
        p.setProperty("interrupted", note.interrupted.toString())
        write(roomId, p)
    }

    /** The pending draft of [roomId], if its audio file is still there. */
    fun load(roomId: String): StagedVoiceNote? {
        val p = read(roomId) ?: return null
        val name = p.getProperty("file") ?: return null
        val file = File(dir, name)
        if (!file.isFile) return null
        val duration = p.getProperty("durationMillis")?.toLongOrNull() ?: return null
        return StagedVoiceNote(file, duration, p.getProperty("interrupted") == "true")
    }

    /** While a segment is being recorded: remembers it next to the base draft [base] (may be
     * `null`) so that, if the process dies, [loadLive] can find the half-written file. */
    fun saveLive(roomId: String, base: StagedVoiceNote?, live: File, liveMillis: Long) {
        val p = Properties()
        if (base != null) {
            p.setProperty("file", base.file.name)
            p.setProperty("durationMillis", base.durationMillis.toString())
            p.setProperty("interrupted", base.interrupted.toString())
        }
        p.setProperty("liveFile", live.name)
        p.setProperty("liveMillis", liveMillis.toString())
        write(roomId, p)
    }

    fun loadLive(roomId: String): Live? {
        val p = read(roomId) ?: return null
        val name = p.getProperty("liveFile") ?: return null
        val file = File(dir, name)
        if (!file.isFile) return null
        return Live(file, p.getProperty("liveMillis")?.toLongOrNull() ?: 0L)
    }

    /** Forgets [roomId]'s draft record; with [deleteFile] also the audio file it pointed to
     * (and a leftover live segment). */
    fun clear(roomId: String, deleteFile: Boolean) {
        if (deleteFile) {
            read(roomId)?.let { p ->
                p.getProperty("file")?.let { File(dir, it).delete() }
                p.getProperty("liveFile")?.let { File(dir, it).delete() }
            }
        }
        propsFile(roomId).delete()
    }
}

/**
 * The voice-capture state machine, with NO Android type in it (recorder, clock-free file naming,
 * OGG join and salvage are injected), so the whole interruption/resume/persistence story is
 * unit-tested. It is a process-level object (see `VoiceCaptureController`), not a Composable's
 * field, which is what lets a recording outlive a rotation / activity recreation.
 *
 * Model: the audio of one note is a finished **base** file (what was already captured, possibly
 * empty) plus at most one **live** segment being recorded now.
 *  - [pause]/[resume]: the user's pause button, in place on the live segment.
 *  - [interrupt]: anything that takes the microphone away. The live segment is closed (never
 *    discarded), appended to the base, saved as a draft flagged `interrupted`, and the session goes
 *    idle. The owner then picks Resume ([start] with that draft as `base`: a NEW segment, joined
 *    to the base when it ends), listen, send, or discard.
 *  - [finish]: same as interrupt but the draft is not flagged.
 *  - [discard]: the ONLY path that deletes audio, called after an explicit choice.
 * Why segments + join rather than `MediaRecorder.pause()` for interruptions: a recorder that lost
 * the microphone or errored often cannot be resumed (or even stopped cleanly), whereas closing the
 * file and starting a fresh recorder works the same in every case, including after a process death.
 */
class VoiceCaptureSession(
    private val newRecorder: (onInterrupted: () -> Unit) -> SegmentRecorder,
    private val store: VoiceDraftStore,
    /** Joins [first] then [second] into a new file; throws if it cannot. Inputs are left alone. */
    private val join: (first: File, second: File) -> File,
    /** Makes a finished-but-possibly-truncated segment file valid again in place; throws if it
     * cannot (nothing usable on disk). */
    private val salvage: (File) -> Unit = {},
    private val deleteFile: (File) -> Unit = { it.delete() },
    /** Called when the recorder stops by itself (error / limit). Default: interrupt the session. */
    private val onRecorderStopped: (VoiceCaptureSession) -> Unit = { it.interrupt() },
) {
    private val _state = MutableStateFlow(VoiceCaptureState())
    val state: StateFlow<VoiceCaptureState> = _state.asStateFlow()

    /** Bumped whenever a draft was written or removed, so a conversation screen can reload it. */
    private val _draftVersion = MutableStateFlow(0)
    val draftVersion: StateFlow<Int> = _draftVersion.asStateFlow()

    private var recorder: SegmentRecorder? = null
    private var base: StagedVoiceNote? = null
    private var roomId: String? = null

    @Synchronized
    fun start(roomId: String, base: StagedVoiceNote? = null): Boolean {
        if (recorder != null) return false
        val rec = newRecorder { onRecorderStopped(this) }
        if (!rec.start()) return false
        recorder = rec
        this.base = base
        this.roomId = roomId
        _state.value = VoiceCaptureState(VoiceCapturePhase.RECORDING, roomId)
        return true
    }

    @Synchronized
    fun pause(): Boolean {
        val rec = recorder ?: return false
        if (_state.value.phase != VoiceCapturePhase.RECORDING) return false
        if (!rec.pause()) return false
        _state.value = _state.value.copy(phase = VoiceCapturePhase.PAUSED)
        return true
    }

    @Synchronized
    fun resume(): Boolean {
        val rec = recorder ?: return false
        if (_state.value.phase != VoiceCapturePhase.PAUSED) return false
        if (!rec.resume()) {
            // The recorder refused: the microphone was taken. Keep the audio as a draft instead.
            interrupt()
            return false
        }
        _state.value = _state.value.copy(phase = VoiceCapturePhase.RECORDING)
        return true
    }

    /** Total active time of the note so far: the base plus the live segment. */
    @Synchronized
    fun elapsedMillis(): Long = (base?.durationMillis ?: 0L) + (recorder?.elapsedActiveMillis() ?: 0L)

    @Synchronized
    fun amplitude(): Int = recorder?.currentAmplitude() ?: 0

    /** Persists a checkpoint of the live segment so a killed process can be recovered ([recover]). */
    @Synchronized
    fun checkpoint() {
        val room = roomId ?: return
        val rec = recorder ?: return
        val live = rec.currentFile() ?: return
        store.saveLive(room, base, live, rec.elapsedActiveMillis())
    }

    /** The draft waiting for a decision in [room], unless a recording for it is running right now
     * (then the base draft is part of that recording, not a separate pending note). */
    @Synchronized
    fun pendingDraft(room: String): StagedVoiceNote? =
        if (recorder != null && roomId == room) null else store.load(room)

    /** Anything took the microphone away. Returns the kept draft (`null` if nothing worth keeping). */
    @Synchronized
    fun interrupt(): StagedVoiceNote? = close(interrupted = true)

    /** The owner finished the recording. `null`: nothing worth keeping (a tap too short). */
    @Synchronized
    fun finish(): StagedVoiceNote? = close(interrupted = false)

    private fun close(interrupted: Boolean): StagedVoiceNote? {
        val rec = recorder ?: return null
        val room = roomId ?: return null
        val previous = base
        recorder = null
        base = null
        roomId = null
        val segment = rec.stopAndFinish()
        val note: StagedVoiceNote? = when {
            segment == null -> previous?.copy(interrupted = interrupted)
            previous == null -> StagedVoiceNote(segment.first, segment.second, interrupted)
            else -> try {
                val joined = join(previous.file, segment.first)
                deleteFile(previous.file)
                deleteFile(segment.first)
                StagedVoiceNote(joined, previous.durationMillis + segment.second, interrupted)
            } catch (e: Exception) {
                // Could not join (should not happen on this app's own files): keep the NEW audio
                // as the draft and leave the previous file where it is, never delete either.
                StagedVoiceNote(segment.first, segment.second, interrupted)
            }
        }
        if (note != null) store.save(room, note) else store.clear(room, deleteFile = false)
        _state.value = VoiceCaptureState()
        _draftVersion.value++
        return note
    }

    /** The owner chose "Discard": throws the live segment AND the base away. */
    @Synchronized
    fun discard() {
        val room = roomId
        recorder?.cancel()
        base?.let { deleteFile(it.file) }
        recorder = null
        base = null
        roomId = null
        if (room != null) store.clear(room, deleteFile = true)
        _state.value = VoiceCaptureState()
        _draftVersion.value++
    }

    /** After the staged note was sent or discarded from the review row. */
    fun draftConsumed(room: String) {
        store.clear(room, deleteFile = false)
        _draftVersion.value++
    }

    /**
     * After a process death: if [room] has a live-segment checkpoint and no recording is running
     * for it, salvage the half-written segment, join it to the base and keep the result as an
     * interrupted draft. `null` if there was nothing to recover.
     */
    @Synchronized
    fun recover(room: String): StagedVoiceNote? {
        if (recorder != null && roomId == room) return null
        val live = store.loadLive(room) ?: return null
        val previous = store.load(room)
        val salvaged = try { salvage(live.file); true } catch (e: Exception) { false }
        val note: StagedVoiceNote? = when {
            !salvaged -> { deleteFile(live.file); previous }
            previous == null -> StagedVoiceNote(live.file, live.durationMillis, interrupted = true)
            else -> try {
                val joined = join(previous.file, live.file)
                deleteFile(previous.file); deleteFile(live.file)
                StagedVoiceNote(joined, previous.durationMillis + live.durationMillis, interrupted = true)
            } catch (e: Exception) {
                StagedVoiceNote(live.file, live.durationMillis, interrupted = true)
            }
        }
        if (note != null) store.save(room, note) else store.clear(room, deleteFile = false)
        _draftVersion.value++
        return note
    }
}
