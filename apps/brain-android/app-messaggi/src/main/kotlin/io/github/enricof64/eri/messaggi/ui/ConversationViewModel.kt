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

data class ConversationUi(val sending: Boolean = false, val loadingOlder: Boolean = false, val error: String? = null)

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
