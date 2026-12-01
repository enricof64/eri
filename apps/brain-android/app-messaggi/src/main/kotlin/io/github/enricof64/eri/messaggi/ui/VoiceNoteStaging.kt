// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import java.io.File
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** One just-recorded, not-yet-sent voice note (feature request, Part B) — the voice-note
 * counterpart of [StagedAttachment], kept as its own parallel type rather than reusing that one:
 * [StagedAttachment] carries a [PickedMedia] with `widthPx`/`heightPx`, neither of which applies
 * to audio. [file] is [VoiceRecorder.stopAndFinish]'s own output file (already a finished,
 * decodable OGG/Opus file — unlike the live, still-recording stream Part A's indicator reads from
 * — so [io.github.enricof64.eri.messaggi.data.WaveformExtractor] can decode it for real, same as
 * a received voice note's bubble). */
data class StagedVoiceNote(
    val file: File,
    val durationMillis: Long,
    /** `true` when the recording was cut short by something other than the owner (call, audio focus
     * lost, headset change, recorder error, process death...): the review row then says so and
     * offers to resume, but the audio is exactly as safe and sendable as any other. */
    val interrupted: Boolean = false,
)

/**
 * The staged-voice-note state machine (feature request, Part B), pulled out of
 * [ConversationViewModel] as its own plain class with NO Android dependency — unlike
 * [ConversationViewModel] itself, which this module's JVM unit tests cannot construct at all
 * (its field initializers reach into a real [android.content.Context] via
 * [io.github.enricof64.eri.messaggi.MessaggiContainer] to build [AudioPlaybackController]/
 * [io.github.enricof64.eri.messaggi.push.MessaggiNotifier], and this module has no Robolectric or
 * a mocking library — see the README — to fake either). There is in fact no existing test of
 * [ConversationViewModel.stagedAttachment] to mirror either, despite that flow's own doc reading
 * as a precedent: only its downstream pure function ([canSendComposer]) is tested. This class is
 * what makes the staging/send/discard STATE TRANSITIONS for a voice note testable at all, same
 * "pull the Android-free core out" move [ActiveTimeAccumulator] makes for
 * [VoiceRecorder]'s pause/resume bookkeeping — see [VoiceNoteStagingTest].
 */
class VoiceNoteStaging {
    private val _staged = MutableStateFlow<StagedVoiceNote?>(null)
    val staged: StateFlow<StagedVoiceNote?> = _staged.asStateFlow()

    /** Stages [file] (just-stopped recording) for review — see [ConversationScreen]'s own doc on
     * the review UI this feeds. */
    fun stage(file: File, durationMillis: Long) {
        _staged.value = StagedVoiceNote(file, durationMillis)
    }

    /** Stages an already-built draft (restored from disk, or closed by an interruption). A no-op
     * when the very same note is already staged. */
    fun stage(note: StagedVoiceNote) {
        if (_staged.value != note) _staged.value = note
    }

    /** The owner tapped "Resume" on the staged note: hands the note back WITHOUT deleting its file
     * (the recording continues from it) and clears the review state. */
    fun takeForResume(): StagedVoiceNote? {
        val current = _staged.value ?: return null
        _staged.value = null
        return current
    }

    /** Discards the staged recording (the owner tapped "Elimina") — deletes the cache file, the same
     * cleanup discipline [io.github.enricof64.eri.messaggi.data.MediaFileCache]'s own doc follows
     * for every other temp-file flow in this app: a cache file nobody is reviewing anymore is
     * never left behind. A no-op if nothing is staged. */
    fun discard() {
        _staged.value?.file?.delete()
        _staged.value = null
    }

    /** Sends the staged recording via [upload] (the actual bytes-read + bridge-send call — kept
     * OUT of this class since it needs [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine],
     * an Android-backed dependency this class deliberately has none of). A no-op if nothing is
     * staged. Clears [staged] only once [upload] is actually about to run (never before — the
     * caller's own "already sending" guard, if any, must see the staged note still present on a
     * guarded-out call) so a second tap while one send is already in flight cannot double-submit.
     * A failed [upload] restores [staged] (never silently drops the recording, keeping the file on
     * disk so a retry can still read it — same discipline
     * [ConversationViewModel.sendStagedAttachment]'s own doc documents for the image/video case);
     * a successful one deletes the file, now redundant once the homeserver has its own copy. */
    suspend fun send(upload: suspend (StagedVoiceNote) -> Unit) {
        val current = _staged.value ?: return
        _staged.value = null
        try {
            upload(current)
            current.file.delete()
        } catch (e: Exception) {
            _staged.value = current
            throw e
        }
    }
}
