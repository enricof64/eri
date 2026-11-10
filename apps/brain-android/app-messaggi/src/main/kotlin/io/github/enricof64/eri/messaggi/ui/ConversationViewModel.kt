package io.github.enricof64.eri.messaggi.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch

data class ConversationUi(
    val sending: Boolean = false,
    val loadingOlder: Boolean = false,
    val error: String? = null,
    /** True while a picked/recorded file is being read+uploaded (P1 points 4/5) — the composer
     * shows an indeterminate progress indicator instead of letting Enrico fire a second send on
     * top of one already in flight (same reasoning as [sending] for a plain text message, just
     * covering a step that can take a lot longer than one PUT). */
    val uploadingMedia: Boolean = false,
)

class ConversationViewModel(private val app: MessaggiContainer, private val roomId: String) : ViewModel() {
    val messages: StateFlow<List<ChatMessage>> =
        app.engine.messages
            .map { it[roomId] ?: emptyList() }
            .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    /** Enrico's TRUE Matrix identity — never the display-only [ChatMessage.mine] fallback (see
     * its own doc). Used only to gate editing (P3 feedback point 4): a message a ghost actually
     * sent can never be edited from here, however it is displayed. */
    val myUserId: String? = app.session.current()?.userId

    private val _ui = MutableStateFlow(ConversationUi())
    val ui: StateFlow<ConversationUi> = _ui.asStateFlow()

    init {
        app.engine.markRead(roomId)
    }

    fun send(body: String) {
        val text = body.trim()
        if (text.isEmpty() || _ui.value.sending) return
        _ui.value = _ui.value.copy(sending = true, error = null)
        viewModelScope.launch {
            try {
                app.engine.send(roomId, text)
                _ui.value = _ui.value.copy(sending = false)
            } catch (e: Exception) {
                _ui.value = _ui.value.copy(sending = false, error = e.message)
            }
        }
    }

    /** Edits an already-sent message (P3 feedback point 4). [ConversationScreen] only ever offers
     * this for a message that passes its own `editable` check (true sender match, WhatsApp room,
     * inside the bridge's edit window) — this just forwards to the engine, same shape as [send]. */
    fun edit(eventId: String, newBody: String) {
        val text = newBody.trim()
        if (text.isEmpty() || _ui.value.sending) return
        _ui.value = _ui.value.copy(sending = true, error = null)
        viewModelScope.launch {
            try {
                app.engine.edit(roomId, eventId, text)
                _ui.value = _ui.value.copy(sending = false)
            } catch (e: Exception) {
                _ui.value = _ui.value.copy(sending = false, error = e.message)
            }
        }
    }

    /** The cap a picked file is checked against BEFORE it is read into memory (P1 point 4/5 —
     * "non bloccare l'UI su file enormi"). See [io.github.enricof64.eri.messaggi.data.
     * MatrixSyncEngine.maxUploadSizeBytes]'s doc: a cached round trip to Synapse's own
     * `/media/config`, never a guess. */
    suspend fun maxUploadSizeBytes(): Long = app.engine.maxUploadSizeBytes()

    /** Common "upload then send" progress/error wrapper for every media kind (P1 points 2-5) —
     * [body] does the actual upload+send (already-read bytes in, nothing back), this just owns
     * [ConversationUi.uploadingMedia]/[ConversationUi.error] around it so each call site
     * (sendImage/sendVideo/sendAudio/sendLocation below) stays a one-liner. */
    private fun launchMediaSend(body: suspend () -> Unit) {
        if (_ui.value.uploadingMedia || _ui.value.sending) return
        _ui.value = _ui.value.copy(uploadingMedia = true, error = null)
        viewModelScope.launch {
            try {
                body()
                _ui.value = _ui.value.copy(uploadingMedia = false)
            } catch (e: Exception) {
                _ui.value = _ui.value.copy(uploadingMedia = false, error = e.message)
            }
        }
    }

    /** [bytes] is already read from the picked `Uri` and already checked against
     * [maxUploadSizeBytes] by the caller ([io.github.enricof64.eri.messaggi.ui.MediaPicking]) —
     * this is purely the "hand it to the engine" step. */
    fun sendImage(bytes: ByteArray, filename: String, mimeType: String, widthPx: Int?, heightPx: Int?) =
        launchMediaSend { app.engine.sendImage(roomId, bytes, filename, mimeType, widthPx, heightPx) }

    fun sendVideo(bytes: ByteArray, filename: String, mimeType: String, durationMillis: Long?, widthPx: Int?, heightPx: Int?) =
        launchMediaSend { app.engine.sendVideo(roomId, bytes, filename, mimeType, durationMillis, widthPx, heightPx) }

    fun sendAudio(bytes: ByteArray, filename: String, mimeType: String, durationMillis: Long?, isVoice: Boolean) =
        launchMediaSend { app.engine.sendAudio(roomId, bytes, filename, mimeType, durationMillis, isVoice) }

    fun sendLocation(latitude: String, longitude: String) =
        launchMediaSend { app.engine.sendLocation(roomId, latitude, longitude) }

    fun loadOlder() {
        if (_ui.value.loadingOlder) return
        _ui.value = _ui.value.copy(loadingOlder = true, error = null)
        viewModelScope.launch {
            // Before this screen called this on every open (not just on an explicit "load more"
            // tap), an unlucky network drop here (e.g. a Tailscale blip) would crash the whole app
            // — `send()` above already guarded against exactly this, this one never did.
            try {
                app.engine.loadOlder(roomId)
            } catch (e: Exception) {
                _ui.value = _ui.value.copy(error = e.message)
            } finally {
                _ui.value = _ui.value.copy(loadingOlder = false)
            }
        }
    }
}
