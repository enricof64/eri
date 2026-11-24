package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.today.ErrorKind
import io.github.enricof64.eri.today.UiError
import io.github.enricof64.eri.today.withUiTimeout
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What writing a Diario entry ended in; the screen turns it into one short sentence. */
sealed interface JournalNotice {
    data object Saved : JournalNotice
    /** [kind] says why (offline, timeout, auth, server): the same sentences every screen uses. */
    data class Failed(val kind: ErrorKind) : JournalNotice
    /** The microphone is off for this app (or there is none). */
    data object MicDenied : JournalNotice
    /** The recording had no sound. */
    data object NothingRecorded : JournalNotice
}

data class JournalWriterUi(val saving: Boolean = false, val notice: JournalNotice? = null, val savedCount: Int = 0, val recording: Boolean = false)

/** Writes one Diario entry (`POST /v1/app/journal`, SPEC §408) and reloads [list]; the text stays in the field on a failure. */
class JournalWriter(
    private val backend: SectionsBackend,
    private val scope: CoroutineScope,
    private val list: Loader<List<JournalEntry>>,
    /** The microphone of the voice entry (SPEC §472); null = no voice entry on this platform. */
    private val recorder: JournalRecorder? = null,
) {
    val canRecord: Boolean get() = recorder != null

    private val _state = MutableStateFlow(JournalWriterUi())
    val state: StateFlow<JournalWriterUi> = _state.asStateFlow()

    fun add(text: String) {
        val t = text.trim()
        if (t.isEmpty() || _state.value.saving) return
        _state.update { it.copy(saving = true, notice = null) }
        scope.launch {
            try {
                withUiTimeout { backend.addJournal(t) }
                _state.update { it.copy(saving = false, notice = JournalNotice.Saved, savedCount = it.savedCount + 1) }
                list.refresh()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(saving = false, notice = JournalNotice.Failed(UiError.classify(e))) }
            }
        }
    }

    /** The mic button: the first tap starts recording, the second stops and sends it to the server (it transcribes and files it). */
    fun toggleVoice() {
        val rec = recorder ?: return
        val st = _state.value
        if (st.saving) return
        if (!st.recording) {
            rec.start { ok -> _state.update { it.copy(recording = ok, notice = if (ok) null else JournalNotice.MicDenied) } }
            return
        }
        _state.update { it.copy(recording = false) }
        val wav = rec.stop()
        if (wav == null) { _state.update { it.copy(notice = JournalNotice.NothingRecorded) }; return }
        _state.update { it.copy(saving = true, notice = null) }
        scope.launch {
            try {
                withUiTimeout { backend.addJournalAudio(wav) }
                _state.update { it.copy(saving = false, notice = JournalNotice.Saved, savedCount = it.savedCount + 1) }
                list.refresh()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(saving = false, notice = JournalNotice.Failed(UiError.classify(e))) }
            }
        }
    }

    fun noticeShown() = _state.update { it.copy(notice = null) }
}
