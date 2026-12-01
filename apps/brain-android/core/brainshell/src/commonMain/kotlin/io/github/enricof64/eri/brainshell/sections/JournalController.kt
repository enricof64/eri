// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.model.JournalAudioResult
import io.github.enricof64.eri.shared.model.JournalDay
import io.github.enricof64.eri.shared.model.JournalDays
import io.github.enricof64.eri.today.ErrorKind
import io.github.enricof64.eri.today.UiError
import io.github.enricof64.eri.today.withUiTimeout
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What writing a Diario entry ended in; the screen turns it into one short sentence. */
sealed interface JournalNotice {
    data object Saved : JournalNotice
    /** [kind] says why (offline, timeout, auth, server): the same sentences every screen uses. [voice] = it was a voice entry. */
    data class Failed(val kind: ErrorKind, val voice: Boolean = false) : JournalNotice
    /** The microphone is off for this app (or there is none). */
    data object MicDenied : JournalNotice
    /** The recording had no sound. */
    data object NothingRecorded : JournalNotice
    /** The audio file the person chose could not be read, or is over [JournalController.MAX_AUDIO] bytes. */
    data object FileBad : JournalNotice
}

data class JournalUi(
    val days: Load<List<JournalDay>> = Load.Loading,
    val saving: Boolean = false,
    /** A voice entry is being transcribed and analysed (up to about a minute). */
    val uploading: Boolean = false,
    /** The server's answer to the last voice entry: transcript, mood, facts kept. */
    val lastVoice: JournalAudioResult? = null,
    val recording: Boolean = false,
    val notice: JournalNotice? = null,
    val savedCount: Int = 0,
)

/**
 * Diario: the entries grouped by day, a written entry, a recorded one, a chosen audio file (Android's screen, SPEC 604; iOS had the
 * first two). The microphone is the host's [JournalRecorder], given to each call: it is made in the screen, where the permission lives.
 */
class JournalController(
    private val backend: JournalBackend,
    private val scope: CoroutineScope,
) {
    private val _state = MutableStateFlow(JournalUi())
    val state: StateFlow<JournalUi> = _state.asStateFlow()
    private var job: Job? = null
    private var started = false

    /** The first load, once. */
    fun start() {
        if (started) return
        started = true
        reload()
    }

    /** Another profile: the data is another person's. */
    fun reset() {
        job?.cancel()
        started = true
        _state.value = JournalUi()
        reload()
    }

    fun reload() {
        job?.cancel()
        val prev = _state.value.days as? Load.Loaded
        _state.update { it.copy(days = prev?.copy(refreshing = true) ?: Load.Loading) }
        job = scope.launch {
            val r = loadResult { JournalDays.group(backend.journal(limit = 120)) }
            _state.update { it.copy(days = r) }
        }
    }

    fun add(text: String) {
        val t = text.trim()
        if (t.isEmpty() || _state.value.saving) return
        _state.update { it.copy(saving = true, notice = null) }
        scope.launch {
            try {
                withUiTimeout { backend.addJournal(t) }
                _state.update { it.copy(saving = false, notice = JournalNotice.Saved, savedCount = it.savedCount + 1) }
                reload()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(saving = false, notice = JournalNotice.Failed(UiError.classify(e))) }
            }
        }
    }

    /** The mic button: the first tap starts recording, the second stops and sends it to the server (it transcribes and files it). */
    fun toggleVoice(rec: JournalRecorder) {
        val st = _state.value
        if (st.saving || st.uploading) return
        if (!st.recording) {
            rec.start { ok -> _state.update { it.copy(recording = ok, notice = if (ok) null else JournalNotice.MicDenied) } }
            return
        }
        _state.update { it.copy(recording = false) }
        scope.launch {
            val bytes = rec.stop()
            if (bytes == null || bytes.isEmpty()) { _state.update { it.copy(notice = JournalNotice.NothingRecorded) }; return@launch }
            upload(bytes, rec.fileName, rec.mime)
        }
    }

    /** «Cancel» while recording, or the screen going away: what was recorded is dropped. */
    fun cancelVoice(rec: JournalRecorder?) {
        rec?.cancel()
        _state.update { if (it.recording) it.copy(recording = false) else it }
    }

    /** A file the person chose; null = it could not be read (or is too big). */
    fun uploadPicked(picked: PickedAudio?) {
        if (picked == null || picked.bytes.isEmpty() || picked.bytes.size > MAX_AUDIO) { _state.update { it.copy(notice = JournalNotice.FileBad) }; return }
        scope.launch { upload(picked.bytes, picked.name, picked.mime) }
    }

    private suspend fun upload(bytes: ByteArray, name: String, mime: String) {
        _state.update { it.copy(uploading = true, lastVoice = null, notice = null) }
        try {
            // the answer is wrapped: withUiTimeout reads a null result as a timeout, and «no answer to show» is a legitimate one
            val r = withUiTimeout(VOICE_TIMEOUT_MS) { Answer(backend.addJournalAudio(bytes, name, mime)) }.result
            _state.update { it.copy(uploading = false, lastVoice = r, notice = if (r == null) JournalNotice.Saved else null, savedCount = it.savedCount + 1) }
            reload()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            _state.update { it.copy(uploading = false, notice = JournalNotice.Failed(UiError.classify(e), voice = true)) }
        }
    }

    fun dismissVoice() = _state.update { it.copy(lastVoice = null) }
    fun noticeShown() = _state.update { it.copy(notice = null) }

    /** Debug design gallery and the parity shots: fixed sample data, no server. */
    fun preview(days: List<JournalDay>, lastVoice: JournalAudioResult? = null) {
        job?.cancel()
        _state.update { it.copy(days = Load.Loaded(days), lastVoice = lastVoice, uploading = false) }
    }

    private class Answer(val result: JournalAudioResult?)

    companion object {
        /** The server takes up to 25 MB of audio. */
        const val MAX_AUDIO = 25 * 1024 * 1024
        /** Transcription and analysis take up to about a minute. */
        const val VOICE_TIMEOUT_MS = 120_000L
    }
}
